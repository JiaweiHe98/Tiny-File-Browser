"""Cross-storage capability, coarse-timestamp, Unicode normalization, and real curl CLI tests."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
from urllib.parse import quote

from .helpers import BUNDLE, ServerCase


def _copy_curl_command(origin: str, href: str, name: str) -> str:
    """Mirror src/tfb/static/js/uploads-core.js copyCurlCommand() verbatim."""
    url = (origin + "/_tfb/download" + href).replace("'", "'\\''")
    safe_name = name.replace("'", "'\\''")
    return (
        f"(f='./{safe_name}'; [ ! -e \"$f\" ] && [ ! -L \"$f\" ] || "
        "{ echo \"Refusing to overwrite existing file: $f\" >&2; exit 1; }; "
        "t=\"$(mktemp './.tfb-curl-XXXXXX')\" || exit 1; "
        f"curl -fL -o \"$t\" '{url}' || {{ rc=$?; rm -f \"$t\"; exit \"$rc\"; }}; "
        "[ ! -e \"$f\" ] && [ ! -L \"$f\" ] || "
        "{ rm -f \"$t\"; echo \"Refusing to overwrite existing file: $f\" >&2; exit 1; }; "
        "(ln \"$t\" \"$f\" 2>/dev/null && rm -f \"$t\") || "
        "{ [ ! -e \"$f\" ] && [ ! -L \"$f\" ] && mv \"$t\" \"$f\"; } || "
        "{ rc=$?; rm -f \"$t\"; exit \"$rc\"; })"
    )


def _mounted_volumes() -> list[tuple[str, Path]]:
    """Return configured multi-storage roots; enforce presence/distinctness when required."""
    specs = (
        ("apfs", "TFB_TEST_APFS_DIR"),
        ("hfsx", "TFB_TEST_HFSX_DIR"),
        ("fat32", "TFB_TEST_FAT32_DIR"),
    )
    require = os.environ.get("TFB_REQUIRE_MULTI_STORAGE") == "1"
    found: list[tuple[str, Path]] = []
    seen_devs: dict[int, str] = {}
    for label, env_key in specs:
        raw = os.environ.get(env_key, "").strip()
        if not raw:
            if require:
                raise AssertionError(f"TFB_REQUIRE_MULTI_STORAGE=1 but {env_key} is unset")
            continue
        p = Path(raw).resolve()
        if not p.is_dir():
            raise AssertionError(f"{env_key}={raw!r} is not an existing directory")
        dev = p.stat().st_dev
        if dev in seen_devs:
            raise AssertionError(f"{label} shares st_dev={dev} with {seen_devs[dev]}")
        seen_devs[dev] = label
        found.append((label, p))
    return found


def _run_volume_server(root: Path):
    cfg = BUNDLE.ServerConfig(
        root=root,
        bind="127.0.0.1",
        port=0,
        read_only=False,
        token=None,
        follow_symlinks=False,
        ws_ping_interval=0.0,
    )
    srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    return srv, t


class CrossStorageAndCliTests(ServerCase):
    def test_v225_cross_storage_volume_capabilities_and_isolation(self) -> None:
        vols: list[tuple[str, Path]] = [("local", self.root)]
        vols.extend(_mounted_volumes())
        expected_keys = {
            "case_insensitive",
            "unicode_normalizing",
            "coarse_timestamps",
            "supports_hardlink",
            "supports_rename_noreplace",
        }
        for label, vol_root in vols:
            with tempfile.TemporaryDirectory(dir=str(vol_root)) as sub:
                work = Path(sub).resolve()
                caps = BUNDLE.get_volume_capabilities(work)
                self.assertEqual(set(caps.keys()), expected_keys, label)
                self.assertTrue(all(isinstance(v, bool) for v in caps.values()), label)
                self.assertEqual(list(work.iterdir()), [], f"{label} left probe residue")
                if label == "fat32":
                    self.assertTrue(caps["coarse_timestamps"], "FAT32 must report coarse_timestamps=True")
                    self.assertTrue(caps["case_insensitive"], "FAT32 must report case_insensitive=True")
                    self.assertFalse(caps["supports_hardlink"], "FAT32 must report supports_hardlink=False")
                elif label == "hfsx":
                    self.assertFalse(caps["case_insensitive"], "HFSX must report case_insensitive=False")
                    self.assertTrue(caps["unicode_normalizing"], "HFSX must report unicode_normalizing=True")

    def test_v225_cross_storage_c01_coarse_timestamp_matrix(self) -> None:
        import http.client
        import json

        vols: list[tuple[str, Path]] = [("local", self.root)]
        vols.extend(_mounted_volumes())
        cutoff = 2 * 1024 * 1024

        for label, vol_root in vols:
            with tempfile.TemporaryDirectory(dir=str(vol_root)) as sub:
                work = Path(sub).resolve()
                caps = BUNDLE.get_volume_capabilities(work)
                srv, thr = _run_volume_server(work)
                host, port = srv.server_address[:2]

                def _req(method: str, path: str, body=None, hdrs=None):
                    conn = http.client.HTTPConnection(host, port, timeout=10)
                    try:
                        payload = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
                        h = dict(hdrs or {})
                        if method == "POST":
                            h.setdefault("X-TFB-Action", "1")
                        if isinstance(body, dict):
                            h.setdefault("Content-Type", "application/json")
                        conn.request(method, path, body=payload, headers=h)
                        resp = conn.getresponse()
                        data = resp.read()
                        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
                    finally:
                        conn.close()

                try:
                    dst = work / "dst"
                    dst.mkdir()
                    dst_id = BUNDLE.make_dir_id(dst)

                    # Immediate 2-byte in-place edit (no timestamp tweak on real coarse volumes; restored timestamps on fine volumes)
                    for op in ("delete", "rename", "move", "save"):
                        fp = work / f"c01_{op}.txt"
                        fp.write_bytes(b"AAhello")
                        st0 = fp.lstat()
                        lst = json.loads(_req("GET", "/_tfb/api/list?path=/")[2].decode("utf-8"))["entries"]
                        ent = next(e for e in lst if e["name"] == fp.name)
                        spec = {"kind": ent["kind"], "rev": ent["rev"]}
                        edit_rev = json.loads(
                            _req("GET", f"/_tfb/api/text?path=/{fp.name}&mode=edit")[2].decode("utf-8")
                        )["rev"]
                        with open(fp, "r+b") as f_rw:
                            f_rw.write(b"BB")
                        if not caps["coarse_timestamps"]:
                            os.utime(fp, ns=(st0.st_atime_ns, st0.st_mtime_ns))

                        if op == "delete":
                            st, _, _ = _req("POST", "/_tfb/api/delete", {"paths": [f"/{fp.name}"], "expected": {f"/{fp.name}": spec}})
                        elif op == "rename":
                            st, _, _ = _req("POST", "/_tfb/api/rename", {"path": f"/{fp.name}", "new_name": f"r_{fp.name}", "expected_rev": spec["rev"], "expected_kind": "file"})
                        elif op == "move":
                            st, _, _ = _req("POST", "/_tfb/api/move", {"sources": [f"/{fp.name}"], "destination": "/dst", "expected": {f"/{fp.name}": spec}, "expected_dest_id": dst_id})
                        else:
                            st, _, _ = _req("POST", "/_tfb/api/save", {"path": f"/{fp.name}", "content": "CLOBBER", "expected_rev": edit_rev})
                        self.assertEqual(st, 409, f"{label} C01 stale {op} returned {st}")
                        self.assertEqual(fp.read_bytes(), b"BBhello", f"{label} C01 stale {op} altered bytes")

                    # Download ETag matrix across 2 B, 2 MiB, and 2 MiB + 1 B
                    for sz_name, payload in (
                        ("d_2b.bin", b"AA"),
                        ("d_2m.bin", b"A" * cutoff),
                        ("d_2m1.bin", b"A" * (cutoff + 1)),
                    ):
                        df = work / sz_name
                        df.write_bytes(payload)
                        st0 = df.lstat()
                        s_g, h_g, _ = _req("GET", f"/_tfb/download/{sz_name}")
                        self.assertEqual(s_g, 200)
                        etag = h_g["etag"]
                        is_large = len(payload) > cutoff
                        self.assertEqual(etag.startswith('W/"'), is_large, f"{label} {sz_name} etag={etag}")
                        with open(df, "r+b") as f_rw:
                            f_rw.write(b"BB")
                        if not caps["coarse_timestamps"]:
                            os.utime(df, ns=(st0.st_atime_ns, st0.st_mtime_ns))
                        s_inm, _, b_inm = _req("GET", f"/_tfb/download/{sz_name}", hdrs={"If-None-Match": etag})
                        self.assertEqual(s_inm, 200, f"{label} {sz_name} INM")
                        self.assertEqual(b_inm[:2], b"BB")
                        s_im, _, _ = _req("GET", f"/_tfb/download/{sz_name}", hdrs={"If-Match": etag, "Range": "bytes=0-1"})
                        self.assertEqual(s_im, 412, f"{label} {sz_name} If-Match")
                        s_ir, _, b_ir = _req("GET", f"/_tfb/download/{sz_name}", hdrs={"If-Range": etag, "Range": "bytes=0-1"})
                        self.assertEqual(s_ir, 200, f"{label} {sz_name} If-Range")
                        self.assertEqual(len(b_ir), len(payload))
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

    def test_v225_cross_storage_c06_unicode_normalization_move_both_orders(self) -> None:
        import http.client
        import json

        vols: list[tuple[str, Path]] = [("local", self.root)]
        vols.extend(_mounted_volumes())

        for label, vol_root in vols:
            with tempfile.TemporaryDirectory(dir=str(vol_root)) as sub:
                work = Path(sub).resolve()
                caps = BUNDLE.get_volume_capabilities(work)
                srv, thr = _run_volume_server(work)
                host, port = srv.server_address[:2]

                def _req(method: str, path: str, body=None):
                    conn = http.client.HTTPConnection(host, port, timeout=10)
                    try:
                        payload = json.dumps(body).encode("utf-8") if isinstance(body, dict) else None
                        hdrs = {"Content-Type": "application/json"} if payload is not None else {}
                        if method == "POST":
                            hdrs["X-TFB-Action"] = "1"
                        conn.request(method, path, body=payload, headers=hdrs)
                        resp = conn.getresponse()
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                    finally:
                        conn.close()

                try:
                    s1 = work / "s1"
                    s2 = work / "s2"
                    dst = work / "dst"
                    for d in (s1, s2, dst):
                        d.mkdir()
                    dst_id = BUNDLE.make_dir_id(dst)
                    nfc_name = unicodedata.normalize("NFC", "caf\u00e9-probe.txt")
                    nfd_name = unicodedata.normalize("NFD", "caf\u00e9-probe.txt")
                    (s1 / nfc_name).write_text("nfc", encoding="utf-8")
                    (s2 / nfd_name).write_text("nfd", encoding="utf-8")
                    e1 = _req("GET", "/_tfb/api/list?path=/s1")[1]["entries"][0]
                    e2 = _req("GET", "/_tfb/api/list?path=/s2")[1]["entries"][0]
                    p1 = f"/s1/{e1['name']}"
                    p2 = f"/s2/{e2['name']}"
                    exp = {p1: {"kind": e1["kind"], "rev": e1["rev"]}, p2: {"kind": e2["kind"], "rev": e2["rev"]}}

                    for order in ([p1, p2], [p2, p1]):
                        st, body = _req(
                            "POST",
                            "/_tfb/api/move",
                            {"sources": order, "destination": "/dst", "expected": exp, "expected_dest_id": dst_id},
                        )
                        if caps["unicode_normalizing"] or caps["case_insensitive"]:
                            self.assertEqual(st, 409, f"{label} order={order}: {body}")
                            self.assertEqual(list(dst.iterdir()), [], f"{label} mutated item 1 before rejecting Unicode alias")
                        else:
                            self.assertEqual(st, 200, f"{label} order={order}: {body}")
                            # Restore back to s1/s2 for second order
                            (dst / e1["name"]).rename(s1 / e1["name"])
                            (dst / e2["name"]).rename(s2 / e2["name"])
                            e1 = _req("GET", "/_tfb/api/list?path=/s1")[1]["entries"][0]
                            e2 = _req("GET", "/_tfb/api/list?path=/s2")[1]["entries"][0]
                            exp = {p1: {"kind": e1["kind"], "rev": e1["rev"]}, p2: {"kind": e2["kind"], "rev": e2["rev"]}}

                    # Case-only pair Kit.txt + kit.txt
                    k1, k2, kdst = work / "k1", work / "k2", work / "kdst"
                    for d in (k1, k2, kdst):
                        d.mkdir()
                    kdst_id = BUNDLE.make_dir_id(kdst)
                    (k1 / "Kit.txt").write_text("upper", encoding="utf-8")
                    (k2 / "kit.txt").write_text("lower", encoding="utf-8")
                    ke1 = _req("GET", "/_tfb/api/list?path=/k1")[1]["entries"][0]
                    ke2 = _req("GET", "/_tfb/api/list?path=/k2")[1]["entries"][0]
                    kexp = {
                        "/k1/Kit.txt": {"kind": ke1["kind"], "rev": ke1["rev"]},
                        "/k2/kit.txt": {"kind": ke2["kind"], "rev": ke2["rev"]},
                    }
                    kst, kbody = _req(
                        "POST",
                        "/_tfb/api/move",
                        {"sources": ["/k1/Kit.txt", "/k2/kit.txt"], "destination": "/kdst", "expected": kexp, "expected_dest_id": kdst_id},
                    )
                    if caps["case_insensitive"]:
                        self.assertEqual(kst, 409, f"{label}: {kbody}")
                        self.assertEqual(list(kdst.iterdir()), [])
                    else:
                        self.assertEqual(kst, 200, f"{label}: {kbody}")
                        self.assertEqual({d.name for d in os.scandir(kdst)}, {"Kit.txt", "kit.txt"})
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

    def test_v225_cross_storage_c03_real_curl_cli_5_state_matrix(self) -> None:
        curl_bin = shutil.which("curl")
        sh_bin = shutil.which("sh")
        self.assertIsNotNone(curl_bin, "curl binary is required for real C03 CLI verification")
        self.assertIsNotNone(sh_bin, "POSIX sh is required for real C03 CLI verification")

        payload_a = hashlib.sha256(b"A").digest() * 4096  # 131,072 B
        payload_b = hashlib.sha256(b"B").digest() * 4096  # 131,072 B
        remote_name = "download.bin"
        (self.root / remote_name).write_bytes(payload_a)
        origin = f"http://{self.host}:{self.port}"
        href = f"/{quote(remote_name, safe='')}"
        cmd = _copy_curl_command(origin, href, remote_name)
        self.assertNotIn("-C -", cmd)

        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        env["NO_PROXY"] = "127.0.0.1,localhost"

        def _run_in(cwd: Path, shell_cmd: str) -> subprocess.CompletedProcess[bytes]:
            return subprocess.run(
                [sh_bin, "-c", shell_cmd],
                cwd=str(cwd),
                env=env,
                capture_output=True,
                timeout=15,
                check=False,
            )

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()

            # State 1: Clean directory -> exit 0, exact A, zero .tfb-curl-* residue
            s1 = base / "state1_clean"
            s1.mkdir()
            r1 = _run_in(s1, cmd)
            self.assertEqual(r1.returncode, 0, r1.stderr.decode("utf-8", "replace"))
            self.assertEqual((s1 / remote_name).read_bytes(), payload_a)
            self.assertEqual([p.name for p in s1.iterdir()], [remote_name])

            # State 2: Pre-existing same-revision partial A -> refused, partial untouched (no blind resume)
            s2 = base / "state2_partial_same"
            s2.mkdir()
            (s2 / remote_name).write_bytes(payload_a[:16384])
            r2 = _run_in(s2, cmd)
            self.assertNotEqual(r2.returncode, 0)
            self.assertEqual((s2 / remote_name).read_bytes(), payload_a[:16384])

            # State 3: Pre-existing partial A after remote replaced with B -> refused, zero splice
            (self.root / remote_name).write_bytes(payload_b)
            s3 = base / "state3_partial_replaced"
            s3.mkdir()
            (s3 / remote_name).write_bytes(payload_a[:24576])
            r3 = _run_in(s3, cmd)
            self.assertNotEqual(r3.returncode, 0)
            self.assertEqual((s3 / remote_name).read_bytes(), payload_a[:24576])

            # State 4: Unrelated smaller same-basename local file -> refused, intact
            s4 = base / "state4_smaller_unrelated"
            s4.mkdir()
            (s4 / remote_name).write_bytes(b"UNRELATED-SMALL")
            r4 = _run_in(s4, cmd)
            self.assertNotEqual(r4.returncode, 0)
            self.assertEqual((s4 / remote_name).read_bytes(), b"UNRELATED-SMALL")

            # State 5: Equal-size and +1 B unrelated local files -> non-zero exit (never 416 exit 0), intact
            for label, local_bytes in (
                ("state5_equal", b"X" * len(payload_b)),
                ("state5_larger", b"Y" * (len(payload_b) + 1)),
            ):
                s5 = base / label
                s5.mkdir()
                (s5 / remote_name).write_bytes(local_bytes)
                r5 = _run_in(s5, cmd)
                self.assertNotEqual(r5.returncode, 0, label)
                self.assertEqual((s5 / remote_name).read_bytes(), local_bytes, label)
                self.assertEqual([p.name for p in s5.iterdir()], [remote_name], label)

            # Extra: broken symlink target refusal & special shell metacharacter filename
            s6 = base / "state6_broken_symlink"
            s6.mkdir()
            (s6 / remote_name).symlink_to(s6 / "nonexistent")
            r6 = _run_in(s6, cmd)
            self.assertNotEqual(r6.returncode, 0)
            self.assertTrue((s6 / remote_name).is_symlink())

            special = "it's $HOME; -rf.txt"
            (self.root / special).write_bytes(b"shell-safe-bytes")
            s7 = base / "state7_special"
            s7.mkdir()
            cmd_sp = _copy_curl_command(origin, f"/{quote(special, safe='')}", special)
            r7 = _run_in(s7, cmd_sp)
            self.assertEqual(r7.returncode, 0, r7.stderr.decode("utf-8", "replace"))
            self.assertEqual((s7 / special).read_bytes(), b"shell-safe-bytes")
            self.assertEqual([p.name for p in s7.iterdir()], [special])

    def test_v225_wave1d_cross_storage_strict_save_rejects_listing_rev_on_all_volumes(self) -> None:
        import http.client
        import json

        vols: list[tuple[str, Path]] = [("local", self.root)]
        vols.extend(_mounted_volumes())

        for label, vol_root in vols:
            with tempfile.TemporaryDirectory(dir=str(vol_root)) as sub:
                work = Path(sub).resolve()
                fp = work / "strict_a01.txt"
                fp.write_bytes(b"hello-strict")
                srv, thr = _run_volume_server(work)
                host, port = srv.server_address[:2]

                def _req(method: str, path: str, body=None):
                    conn = http.client.HTTPConnection(host, port, timeout=10)
                    try:
                        payload = json.dumps(body).encode("utf-8") if isinstance(body, dict) else None
                        hdrs = {"Content-Type": "application/json"} if payload is not None else {}
                        if method == "POST":
                            hdrs["X-TFB-Action"] = "1"
                        conn.request(method, path, body=payload, headers=hdrs)
                        resp = conn.getresponse()
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                    finally:
                        conn.close()

                try:
                    st_l, d_l = _req("GET", "/_tfb/api/list?path=/")
                    self.assertEqual(st_l, 200, label)
                    ent = next(e for e in d_l["entries"] if e["name"] == "strict_a01.txt")
                    listing_rev = str(ent["rev"])

                    st_rej, d_rej = _req(
                        "POST",
                        "/_tfb/api/save",
                        {"path": "/strict_a01.txt", "content": "CLOBBER", "expected_rev": listing_rev},
                    )
                    self.assertEqual(st_rej, 409, f"{label} listing_rev={listing_rev}: {d_rej}")
                    self.assertEqual(d_rej.get("code"), "conflict", label)
                    self.assertEqual(d_rej.get("reason"), "edit_baseline_required", label)
                    self.assertEqual(fp.read_bytes(), b"hello-strict", label)

                    st_ed, d_ed = _req("GET", "/_tfb/api/text?path=/strict_a01.txt&mode=edit")
                    self.assertEqual(st_ed, 200, f"{label}: {d_ed}")
                    edit_rev = str(d_ed["rev"])
                    self.assertEqual(edit_rev.count(":"), 7, f"{label}: {edit_rev}")

                    st_ok, d_ok = _req(
                        "POST",
                        "/_tfb/api/save",
                        {"path": "/strict_a01.txt", "content": "updated-strict", "expected_rev": edit_rev},
                    )
                    self.assertEqual(st_ok, 200, f"{label}: {d_ok}")
                    self.assertEqual(fp.read_bytes(), b"updated-strict", label)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

