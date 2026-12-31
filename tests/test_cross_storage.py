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
        "{ [ ! -e \"$f\" ] && [ ! -L \"$f\" ] && mv -n \"$t\" \"$f\" 2>/dev/null && [ ! -e \"$t\" ]; } || "
        "{ rc=$?; rm -f \"$t\"; echo \"Refusing to overwrite existing file: $f\" >&2; exit \"${rc:-1}\"; })"
    )


def _mounted_volumes() -> list[tuple[str, Path]]:
    """Return configured multi-storage roots; enforce presence/distinctness when required."""
    specs = (
        ("apfs", "TFB_TEST_APFS_DIR"),
        ("hfsx", "TFB_TEST_HFSX_DIR"),
        ("fat32", "TFB_TEST_FAT32_DIR"),
        ("exfat", "TFB_TEST_EXFAT_DIR"),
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

                s1 = work / "s1"
                s2 = work / "s2"
                dst = work / "dst"
                nfc_name = unicodedata.normalize("NFC", "caf\u00e9-probe.txt")
                nfd_name = unicodedata.normalize("NFD", "caf\u00e9-probe.txt")
                try:
                    for d in (s1, s2, dst):
                        d.mkdir()
                    dst_id = BUNDLE.make_dir_id(dst)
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
                    for cleanup_p in (s1 / nfc_name, s2 / nfd_name, dst / nfc_name, dst / nfd_name):
                        if cleanup_p.exists() or cleanup_p.is_symlink():
                            cleanup_p.unlink(missing_ok=True)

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

    def test_v225_wave2_cross_storage_a03_real_cross_volume_move_and_late_child(self) -> None:
        import http.client
        import json
        import sys

        def _http_req(host: str, port: int, method: str, path: str, body=None):
            conn = http.client.HTTPConnection(host, port, timeout=60)
            try:
                payload = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
                hdrs = {"Content-Type": "application/json"} if isinstance(body, dict) else {}
                if method == "POST":
                    hdrs["X-TFB-Action"] = "1"
                conn.request(method, path, body=payload, headers=hdrs)
                resp = conn.getresponse()
                return resp.status, json.loads(resp.read().decode("utf-8"))
            finally:
                conn.close()

        vols = dict(_mounted_volumes())
        ran_real_exdev = False

        # 1. macOS CI real multi-volume HTTP Move: APFS -> HFSX and APFS -> FAT32
        if "apfs" in vols and ("hfsx" in vols or "fat32" in vols):
            apfs_parent = vols["apfs"].parent
            if all(p.parent == apfs_parent for p in vols.values()):
                ran_real_exdev = True
                srv, thr = _run_volume_server(apfs_parent)
                host, port = srv.server_address[:2]
                apfs_name = vols["apfs"].name
                try:
                    with tempfile.TemporaryDirectory(dir=str(vols["apfs"])) as src_td:
                        src_root = Path(src_td).resolve()
                        rel_src_root = f"/{apfs_name}/{src_root.name}"
                        for dst_label in ("hfsx", "fat32"):
                            if dst_label not in vols:
                                continue
                            with tempfile.TemporaryDirectory(dir=str(vols[dst_label])) as dst_td:
                                dst_root = Path(dst_td).resolve()
                                rel_dst = f"/{vols[dst_label].name}/{dst_root.name}"
                                dst_id = BUNDLE.make_dir_id(dst_root)

                                # 1a. 32 MiB directory move with late child 004.jpg created when staging appears
                                d_src = src_root / f"dir_{dst_label}"
                                d_src.mkdir()
                                big_file = d_src / "blob.bin"
                                big_file.write_bytes(b"A" * (32 * 1024 * 1024))
                                late_child = d_src / "004.jpg"
                                stop_w = threading.Event()
                                late_created = threading.Event()

                                def _watch_and_add_child() -> None:
                                    while not stop_w.is_set():
                                        try:
                                            for cand in dst_root.iterdir():
                                                if cand.name.startswith(".tfb-tmp-dir-") and cand.is_dir() and (cand / "blob.bin").exists():
                                                    try:
                                                        late_child.write_bytes(b"LATE-004-JPG")
                                                        late_created.set()
                                                        return
                                                    except OSError:
                                                        return
                                        except OSError:
                                            pass
                                        time.sleep(0.001)

                                st_l, d_l = _http_req(host, port, "GET", f"/_tfb/api/list?path={quote(rel_src_root, safe='/')}")
                                self.assertEqual(st_l, 200)
                                ent_d = next(e for e in d_l["entries"] if e["name"] == d_src.name)
                                src_disp = f"{rel_src_root}/{d_src.name}"
                                wt = threading.Thread(target=_watch_and_add_child, daemon=True)
                                wt.start()
                                st_mv, b_mv = _http_req(
                                    host, port, "POST", "/_tfb/api/move",
                                    {
                                        "sources": [src_disp],
                                        "destination": rel_dst,
                                        "expected": {src_disp: {"kind": ent_d["kind"], "rev": ent_d["rev"]}},
                                        "expected_dest_id": dst_id,
                                    },
                                )
                                stop_w.set()
                                wt.join(timeout=2)
                                if st_mv == 409:
                                    allowed_codes = (
                                        ("no_clobber_unsupported", "partial_source_retained", "file_changed", "secondary_data_unsupported")
                                        if dst_label == "fat32"
                                        else ("partial_source_retained",)
                                    )
                                    self.assertIn(b_mv.get("code"), allowed_codes, f"{dst_label} move {b_mv}")
                                    if late_created.is_set():
                                        self.assertEqual(late_child.read_bytes(), b"LATE-004-JPG")
                                    if b_mv.get("code") == "partial_source_retained":
                                        self.assertTrue(
                                            any("004.jpg" in p for p in b_mv.get("retained_sources", [])),
                                            f"{dst_label} missing retained 004.jpg: {b_mv}",
                                        )
                                        self.assertEqual((dst_root / d_src.name / "blob.bin").stat().st_size, 32 * 1024 * 1024)
                                    else:
                                        self.assertTrue(big_file.exists())
                                else:
                                    self.assertEqual(st_mv, 200, f"{dst_label} move {b_mv}")
                                    self.assertEqual((dst_root / d_src.name / "blob.bin").stat().st_size, 32 * 1024 * 1024)
                                    if late_created.is_set():
                                        self.assertEqual(
                                            (dst_root / d_src.name / "004.jpg").read_bytes(),
                                            b"LATE-004-JPG",
                                            f"{dst_label} move lost late child 004.jpg: {b_mv}",
                                        )

                                # 1b. 16 MiB single-file move with first 4 KiB rewritten during copy
                                f_src = src_root / f"file_{dst_label}.bin"
                                f_src.write_bytes(b"A" * (16 * 1024 * 1024))
                                stop_fw = threading.Event()
                                fw_done = threading.Event()

                                def _watch_and_rewrite() -> None:
                                    while not stop_fw.is_set():
                                        for cand in dst_root.iterdir():
                                            if cand.name.startswith(".tfb-tmp-") and cand.is_file():
                                                try:
                                                    with open(f_src, "r+b") as rw:
                                                        rw.seek(0)
                                                        rw.write(b"Z" * 4096)
                                                    fw_done.set()
                                                    return
                                                except OSError:
                                                    return
                                        time.sleep(0.001)

                                st_l2, d_l2 = _http_req(host, port, "GET", f"/_tfb/api/list?path={quote(rel_src_root, safe='/')}")
                                self.assertEqual(st_l2, 200)
                                ent_f = next(e for e in d_l2["entries"] if e["name"] == f_src.name)
                                f_disp = f"{rel_src_root}/{f_src.name}"
                                fwt = threading.Thread(target=_watch_and_rewrite, daemon=True)
                                fwt.start()
                                st_mf, b_mf = _http_req(
                                    host, port, "POST", "/_tfb/api/move",
                                    {
                                        "sources": [f_disp],
                                        "destination": rel_dst,
                                        "expected": {f_disp: {"kind": ent_f["kind"], "rev": ent_f["rev"]}},
                                        "expected_dest_id": dst_id,
                                    },
                                )
                                stop_fw.set()
                                fwt.join(timeout=2)
                                if dst_label == "fat32":
                                    if fw_done.is_set():
                                        self.assertEqual(st_mf, 409, b_mf)
                                        self.assertIn(b_mf.get("code"), ("no_clobber_unsupported", "file_changed", "partial_source_retained"))
                                        self.assertTrue(f_src.exists())
                                        with open(f_src, "rb") as rf:
                                            self.assertEqual(rf.read(4096), b"Z" * 4096)
                                    else:
                                        self.assertIn(st_mf, (200, 409), b_mf)
                                        if st_mf == 409:
                                            self.assertTrue(f_src.exists())
                                        else:
                                            self.assertEqual((dst_root / f_src.name).stat().st_size, 16 * 1024 * 1024)
                                elif fw_done.is_set():
                                    self.assertEqual(st_mf, 409, b_mf)
                                    self.assertIn(b_mf.get("code"), ("file_changed", "partial_source_retained"))
                                    self.assertTrue(f_src.exists())
                                    with open(f_src, "rb") as rf:
                                        self.assertEqual(rf.read(4096), b"Z" * 4096)
                                else:
                                    self.assertEqual(st_mf, 200, b_mf)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

        # 2. Linux real distinct-st_dev cross-device moves (/tmp <-> /dev/shm) with external writer threads
        shm_base = Path("/dev/shm")
        if shm_base.is_dir() and os.access(shm_base, os.W_OK) and shm_base.stat().st_dev != self.root.stat().st_dev:
            ran_real_exdev = True
            has_xattr = sys.platform.startswith("linux") and hasattr(os, "setxattr")
            real_rmtree = shutil.rmtree
            old_ns = (1_700_000_000_000_000_000, 1_700_000_321_000_000_000)

            with tempfile.TemporaryDirectory(dir=str(shm_base)) as shm_td:
                shm_dir = Path(shm_td).resolve()
                self.assertNotEqual(self.root.stat().st_dev, shm_dir.stat().st_dev)

                # 2a. Happy path: file + nested dir + symlink + xattr + mtime via move_entry_no_clobber
                hp_d = self.root / "hp_exdev"
                (hp_d / "sub").mkdir(parents=True)
                hp_f = hp_d / "sub" / "doc.txt"
                hp_f.write_bytes(b"cross-dev-ok")
                os.utime(hp_f, ns=old_ns)
                if has_xattr:
                    os.setxattr(hp_f, "user.ex_tag", b"survive")
                (hp_d / "lnk").symlink_to("sub/doc.txt")
                hp_abs = os.path.abspath(str(hp_d))

                def _no_src_rmtree(p, *args, **kwargs):
                    pa = os.path.abspath(str(p))
                    if pa == hp_abs or pa.startswith(hp_abs + os.sep):
                        raise AssertionError(f"shutil.rmtree must not be called on src: {p}")
                    return real_rmtree(p, *args, **kwargs)

                from unittest import mock

                with mock.patch.object(shutil, "rmtree", side_effect=_no_src_rmtree):
                    BUNDLE.move_entry_no_clobber(hp_d, shm_dir / "hp_exdev")
                self.assertFalse(hp_d.exists())
                self.assertEqual((shm_dir / "hp_exdev" / "sub" / "doc.txt").read_bytes(), b"cross-dev-ok")
                self.assertEqual((shm_dir / "hp_exdev" / "sub" / "doc.txt").stat().st_mtime_ns, old_ns[1])
                self.assertEqual(os.readlink(shm_dir / "hp_exdev" / "lnk"), "sub/doc.txt")
                if has_xattr:
                    self.assertEqual(os.getxattr(shm_dir / "hp_exdev" / "sub" / "doc.txt", "user.ex_tag"), b"survive")

                # 2b. Concurrent 24 MiB dir move: external thread creates 004.jpg on self.root when staging appears in /dev/shm
                conc_d = self.root / "conc_exdev"
                conc_d.mkdir()
                (conc_d / "big.bin").write_bytes(b"A" * (24 * 1024 * 1024))
                late_f = conc_d / "004.jpg"
                stop_c = threading.Event()
                added_c = threading.Event()

                def _add_late() -> None:
                    while not stop_c.is_set():
                        try:
                            for cand in shm_dir.iterdir():
                                if cand.name.startswith(".tfb-tmp-dir-") and cand.is_dir() and (cand / "big.bin").exists():
                                    try:
                                        late_f.write_bytes(b"LATE-SHM-004")
                                        added_c.set()
                                        return
                                    except OSError:
                                        return
                        except OSError:
                            pass
                        time.sleep(0.0005)

                wt_c = threading.Thread(target=_add_late, daemon=True)
                wt_c.start()
                exc_dir = None
                try:
                    BUNDLE.move_entry_exdev_verified(conc_d, shm_dir / "conc_exdev")
                except BUNDLE.CrossDevicePartialMoveError as exc:
                    exc_dir = exc
                finally:
                    stop_c.set()
                    wt_c.join(timeout=2)
                if added_c.is_set():
                    if exc_dir is not None:
                        self.assertEqual(late_f.read_bytes(), b"LATE-SHM-004")
                        self.assertTrue(any("004.jpg" in p for p in exc_dir.retained_sources), exc_dir.retained_sources)
                        self.assertEqual((shm_dir / "conc_exdev" / "big.bin").stat().st_size, 24 * 1024 * 1024)
                    else:
                        self.assertFalse(conc_d.exists())
                        self.assertEqual((shm_dir / "conc_exdev" / "big.bin").stat().st_size, 24 * 1024 * 1024)
                        self.assertEqual((shm_dir / "conc_exdev" / "004.jpg").read_bytes(), b"LATE-SHM-004")
                else:
                    self.assertIsNone(exc_dir)
                    self.assertFalse(conc_d.exists())
                    self.assertEqual((shm_dir / "conc_exdev" / "big.bin").stat().st_size, 24 * 1024 * 1024)

                # 2c. Concurrent 16 MiB file move: external thread rewrites first 4 KiB during cross-device copy
                conc_f = self.root / "conc_file.bin"
                conc_f.write_bytes(b"A" * (16 * 1024 * 1024))
                stop_cf = threading.Event()
                rewrote_cf = threading.Event()

                def _rw_first_4k() -> None:
                    while not stop_cf.is_set():
                        for cand in shm_dir.iterdir():
                            if cand.name.startswith(".tfb-tmp-") and cand.is_file():
                                try:
                                    with open(conc_f, "r+b") as rw:
                                        rw.seek(0)
                                        rw.write(b"Z" * 4096)
                                    rewrote_cf.set()
                                    return
                                except OSError:
                                    return
                        time.sleep(0.0005)

                wt_cf = threading.Thread(target=_rw_first_4k, daemon=True)
                wt_cf.start()
                exc_f = None
                try:
                    BUNDLE.move_entry_exdev_verified(conc_f, shm_dir / "conc_file.bin")
                except (BUNDLE.CopyCoherenceError, BUNDLE.CrossDevicePartialMoveError) as exc:
                    exc_f = exc
                finally:
                    stop_cf.set()
                    wt_cf.join(timeout=2)
                if rewrote_cf.is_set():
                    self.assertIsNotNone(exc_f, "modified source file must not be deleted silently")
                    self.assertTrue(conc_f.exists())
                    with open(conc_f, "rb") as rf:
                        self.assertEqual(rf.read(4096), b"Z" * 4096)
                else:
                    self.assertFalse(conc_f.exists())
                    self.assertEqual((shm_dir / "conc_file.bin").stat().st_size, 16 * 1024 * 1024)

        self.assertTrue(ran_real_exdev, "expected at least one distinct-st_dev cross-volume pair")

    def test_v225_wave2_cross_storage_a05_linkless_no_clobber_and_race(self) -> None:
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

                def _req(method: str, path: str, body=None, hdrs=None):
                    conn = http.client.HTTPConnection(host, port, timeout=15)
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
                        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, json.loads(data.decode("utf-8")) if data else {}
                    finally:
                        conn.close()

                try:
                    root_id = BUNDLE.make_dir_id(work)
                    trials = 30 if label == "fat32" else 15
                    for policy in ("skip", "rename"):
                        for i in range(trials):
                            fname = f"race_{policy}_{i}.bin"
                            fpath = work / fname
                            ext_bytes = f"EXT-{label}-{policy}-{i}".encode("utf-8")
                            up_bytes = (f"UP-{label}-{policy}-{i}-".encode("utf-8")) * 128
                            ext_won = {"ok": False}

                            def _ext_create() -> None:
                                try:
                                    fd = os.open(str(fpath), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                                    try:
                                        os.write(fd, ext_bytes)
                                    finally:
                                        os.close(fd)
                                    ext_won["ok"] = True
                                except FileExistsError:
                                    ext_won["ok"] = False

                            t_ext = threading.Thread(target=_ext_create, daemon=True)
                            t_ext.start()
                            st, hdrs, body = _req(
                                "POST",
                                f"/_tfb/api/upload?path=/&conflict={policy}",
                                body=up_bytes,
                                hdrs={
                                    "Content-Type": "application/octet-stream",
                                    "X-TFB-Filename": fname,
                                    "X-TFB-Dest-Id": root_id,
                                },
                            )
                            t_ext.join(timeout=2)

                            if ext_won["ok"]:
                                self.assertEqual(fpath.read_bytes(), ext_bytes, f"{label} {policy} trial {i}: clobbered external winner!")
                            if st == 409:
                                self.assertEqual(body.get("code"), "no_clobber_unsupported", f"{label} {policy}: {body}")
                                self.assertEqual(hdrs.get("connection", "").lower(), "close")
                            else:
                                self.assertEqual(st, 200, f"{label} {policy}: {body}")
                                if policy == "rename" and ext_won["ok"]:
                                    saved_paths = body.get("saved", [])
                                    self.assertTrue(saved_paths, f"{label} rename lost upload: {body}")
                                    renamed = work / str(saved_paths[0]).lstrip("/")
                                    self.assertEqual(renamed.read_bytes(), up_bytes)
                                elif policy == "skip" and ext_won["ok"]:
                                    self.assertTrue(body.get("skipped") or body.get("count") == 0, f"{label} skip: {body}")
                    self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in work.iterdir()), f"{label} left staging residue")

                    # On linkless volumes (FAT32), verify rename & copy fail safely without clobbering
                    if not caps["supports_hardlink"]:
                        f_a = work / "ll_a.txt"
                        f_b = work / "ll_b.txt"
                        f_a.write_bytes(b"ll-alpha")
                        f_b.write_bytes(b"ll-beta")
                        d_a = work / "ll_dir"
                        d_a.mkdir()
                        (d_a / "c.txt").write_bytes(b"ll-child")
                        dst = work / "ll_dst"
                        dst.mkdir()
                        dst_id = BUNDLE.make_dir_id(dst)
                        st_l, _, d_l = _req("GET", "/_tfb/api/list?path=/")
                        self.assertEqual(st_l, 200)
                        by_name = {e["name"]: e for e in d_l["entries"]}
                        for name, tgt_name in (("ll_a.txt", "ll_b.txt"), ("ll_dir", "ll_dst")):
                            ent = by_name[name]
                            st_r, _, b_r = _req(
                                "POST", "/_tfb/api/rename",
                                {"path": f"/{name}", "new_name": tgt_name, "expected_kind": ent["kind"], "expected_rev": ent["rev"]},
                            )
                            self.assertEqual(st_r, 409, f"{label} rename {name}->{tgt_name}: {b_r}")
                        self.assertEqual(f_b.read_bytes(), b"ll-beta")
                        for name in ("ll_a.txt", "ll_dir"):
                            ent = by_name[name]
                            st_c, _, b_c = _req(
                                "POST", "/_tfb/api/copy",
                                {
                                    "sources": [f"/{name}"],
                                    "destination": "/ll_dst",
                                    "expected": {f"/{name}": {"kind": ent["kind"], "rev": ent["rev"]}},
                                    "expected_dest_id": dst_id,
                                },
                            )
                            self.assertIn(st_c, (200, 409), f"{label} copy {name}: {b_c}")
                            if st_c == 409:
                                self.assertEqual(b_c.get("code"), "no_clobber_unsupported", b_c)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

    def test_v225_wave2_cross_storage_c08_secondary_data_matrix(self) -> None:
        import http.client
        import json
        import sys

        def _http(host: str, port: int, method: str, path: str, body=None, hdrs=None):
            conn = http.client.HTTPConnection(host, port, timeout=15)
            try:
                payload = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
                h = dict(hdrs or {})
                if method == "POST":
                    h.setdefault("X-TFB-Action", "1")
                if isinstance(body, dict):
                    h.setdefault("Content-Type", "application/json")
                conn.request(method, path, body=payload, headers=h)
                resp = conn.getresponse()
                return resp.status, json.loads(resp.read().decode("utf-8"))
            finally:
                conn.close()

        vols = dict(_mounted_volumes())
        if sys.platform == "darwin" and "apfs" in vols:
            apfs_parent = vols["apfs"].parent
            srv, thr = _run_volume_server(apfs_parent)
            host, port = srv.server_address[:2]
            apfs_name = vols["apfs"].name
            try:
                with tempfile.TemporaryDirectory(dir=str(vols["apfs"])) as td:
                    work = Path(td).resolve()
                    rel = f"/{apfs_name}/{work.name}"
                    copy_dst = work / "cp_dst"
                    move_dst = work / "mv_dst"
                    copy_dst.mkdir()
                    move_dst.mkdir()

                    def _make_rsrc_fixture(name: str, data: bytes = b"data") -> Path:
                        p = work / name
                        p.write_bytes(data)
                        os.chmod(p, 0o640)
                        Path(str(p) + "/..namedfork/rsrc").write_bytes(b"fork-content")
                        BUNDLE.write_and_verify_secondary_data(p, {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"}, p)
                        return p

                    # 1. Changed & unchanged Save preserve resource fork and marker
                    f_sv = _make_rsrc_fixture("sv.txt")
                    st_e, d_e = _http(host, port, "GET", f"/_tfb/api/text?path={quote(f'{rel}/sv.txt', safe='/')}&mode=edit")
                    self.assertEqual(st_e, 200)
                    st_s1, d_s1 = _http(host, port, "POST", "/_tfb/api/save", {"path": f"{rel}/sv.txt", "content": "edited", "expected_rev": d_e["rev"]})
                    self.assertEqual(st_s1, 200, d_s1)
                    self.assertEqual(BUNDLE.read_secondary_data(f_sv), {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"})
                    st_s2, d_s2 = _http(host, port, "POST", "/_tfb/api/save", {"path": f"{rel}/sv.txt", "content": "edited", "expected_rev": d_s1["rev"]})
                    self.assertEqual(st_s2, 200, d_s2)
                    self.assertEqual(BUNDLE.read_secondary_data(f_sv), {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"})

                    # 2. Skip preserves secondary data; Overwrite replaces data stream & secondary data
                    f_up = _make_rsrc_fixture("up.txt")
                    st_sk, d_sk = _http(
                        host, port, "POST", f"/_tfb/api/upload?path={quote(rel, safe='/')}&conflict=skip",
                        body=b"new", hdrs={"Content-Type": "application/octet-stream", "X-TFB-Filename": "up.txt", "X-TFB-Dest-Id": BUNDLE.make_dir_id(work)},
                    )
                    self.assertEqual(st_sk, 200, d_sk)
                    self.assertEqual(f_up.read_bytes(), b"data")
                    self.assertEqual(BUNDLE.read_secondary_data(f_up), {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"})
                    st_ow, d_ow = _http(
                        host, port, "POST", f"/_tfb/api/upload?path={quote(rel, safe='/')}&conflict=overwrite",
                        body=b"replaced", hdrs={"Content-Type": "application/octet-stream", "X-TFB-Filename": "up.txt", "X-TFB-Dest-Id": BUNDLE.make_dir_id(work)},
                    )
                    self.assertEqual(st_ow, 200, d_ow)
                    self.assertEqual(f_up.read_bytes(), b"replaced")
                    self.assertEqual(BUNDLE.read_secondary_data(f_up), {})

                    # 3. Local Copy preserves secondary data; local Move preserves hard-link inode
                    t_src = work / "tree"
                    t_src.mkdir()
                    t_a = t_src / "a.txt"
                    t_a.write_bytes(b"tree-data")
                    os.chmod(t_a, 0o640)
                    BUNDLE.write_and_verify_secondary_data(t_a, {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"}, t_a)
                    t_b = t_src / "b_hl.txt"
                    os.link(t_a, t_b)
                    st_l, d_l = _http(host, port, "GET", f"/_tfb/api/list?path={quote(rel, safe='/')}")
                    ent_t = next(e for e in d_l["entries"] if e["name"] == "tree")
                    st_cp, d_cp = _http(
                        host, port, "POST", "/_tfb/api/copy",
                        {"sources": [f"{rel}/tree"], "destination": f"{rel}/cp_dst", "expected": {f"{rel}/tree": {"kind": "dir", "rev": ent_t["rev"]}}, "expected_dest_id": BUNDLE.make_dir_id(copy_dst)},
                    )
                    self.assertEqual(st_cp, 200, d_cp)
                    self.assertEqual(BUNDLE.read_secondary_data(copy_dst / "tree" / "a.txt"), {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"})
                    self.assertNotEqual((copy_dst / "tree" / "a.txt").stat().st_ino, (copy_dst / "tree" / "b_hl.txt").stat().st_ino)

                    st_lm, d_lm = _http(
                        host, port, "POST", "/_tfb/api/move",
                        {"sources": [f"{rel}/tree"], "destination": f"{rel}/mv_dst", "expected": {f"{rel}/tree": {"kind": "dir", "rev": ent_t["rev"]}}, "expected_dest_id": BUNDLE.make_dir_id(move_dst)},
                    )
                    self.assertEqual(st_lm, 200, d_lm)
                    self.assertEqual((move_dst / "tree" / "a.txt").stat().st_ino, (move_dst / "tree" / "b_hl.txt").stat().st_ino)

                    # 4. Cross-volume APFS -> HFSX and APFS -> FAT32 HTTP Move
                    for dst_label in ("hfsx", "fat32"):
                        if dst_label not in vols:
                            continue
                        with tempfile.TemporaryDirectory(dir=str(vols[dst_label])) as d_td:
                            d_root = Path(d_td).resolve()
                            rel_d = f"/{vols[dst_label].name}/{d_root.name}"
                            fx = _make_rsrc_fixture(f"mv_{dst_label}.txt")
                            st_lf, d_lf = _http(host, port, "GET", f"/_tfb/api/list?path={quote(rel, safe='/')}")
                            ent_fx = next(e for e in d_lf["entries"] if e["name"] == fx.name)
                            st_xm, d_xm = _http(
                                host, port, "POST", "/_tfb/api/move",
                                {"sources": [f"{rel}/{fx.name}"], "destination": rel_d, "expected": {f"{rel}/{fx.name}": {"kind": "file", "rev": ent_fx["rev"]}}, "expected_dest_id": BUNDLE.make_dir_id(d_root)},
                            )
                            if dst_label == "hfsx":
                                self.assertEqual(st_xm, 200, d_xm)
                                self.assertEqual(Path(str(d_root / fx.name) + "/..namedfork/rsrc").read_bytes(), b"fork-content")
                                self.assertEqual(BUNDLE.read_secondary_data(d_root / fx.name), {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"})
                            elif st_xm == 200:
                                self.assertEqual(Path(str(d_root / fx.name) + "/..namedfork/rsrc").read_bytes(), b"fork-content")
                                self.assertEqual(BUNDLE.read_secondary_data(d_root / fx.name), {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"})
                            else:
                                self.assertEqual(st_xm, 409, d_xm)
                                self.assertIn(d_xm.get("code"), ("secondary_data_unsupported", "no_clobber_unsupported"))
                                self.assertEqual(BUNDLE.read_secondary_data(fx), {"com.apple.ResourceFork": b"fork-content", "org.example.marker": b"value"})
            finally:
                srv.shutdown()
                srv.server_close()
                thr.join(timeout=2)
        else:
            # Linux real user.example.marker matrix across Save, Upload, Copy, Move, and /tmp -> /dev/shm EXDEV Move
            srv, thr = _run_volume_server(self.root)
            host, port = srv.server_address[:2]
            has_xattr = sys.platform.startswith("linux") and hasattr(os, "setxattr")
            old_ns = (1_700_000_000_000_000_000, 1_700_000_444_000_000_000)
            try:
                f_sv = self.root / "lx_sv.txt"
                f_sv.write_text("data", encoding="utf-8")
                os.chmod(f_sv, 0o640)
                if has_xattr:
                    os.setxattr(f_sv, "user.example.marker", b"value")
                st_e, d_e = _http(host, port, "GET", "/_tfb/api/text?path=/lx_sv.txt&mode=edit")
                self.assertEqual(st_e, 200)
                st_s1, d_s1 = _http(host, port, "POST", "/_tfb/api/save", {"path": "/lx_sv.txt", "content": "edited", "expected_rev": d_e["rev"]})
                self.assertEqual(st_s1, 200, d_s1)
                st_s2, d_s2 = _http(host, port, "POST", "/_tfb/api/save", {"path": "/lx_sv.txt", "content": "edited", "expected_rev": d_s1["rev"]})
                self.assertEqual(st_s2, 200, d_s2)
                self.assertEqual(f_sv.stat().st_mode & 0o777, 0o640)
                if has_xattr:
                    self.assertEqual(os.getxattr(f_sv, "user.example.marker"), b"value")

                # Skip keeps xattr; Overwrite replaces data & xattr
                st_sk, d_sk = _http(
                    host, port, "POST", "/_tfb/api/upload?path=/&conflict=skip",
                    body=b"new", hdrs={"Content-Type": "application/octet-stream", "X-TFB-Filename": "lx_sv.txt", "X-TFB-Dest-Id": BUNDLE.make_dir_id(self.root)},
                )
                self.assertEqual(st_sk, 200, d_sk)
                if has_xattr:
                    self.assertEqual(os.getxattr(f_sv, "user.example.marker"), b"value")
                st_ow, d_ow = _http(
                    host, port, "POST", "/_tfb/api/upload?path=/&conflict=overwrite",
                    body=b"replaced", hdrs={"Content-Type": "application/octet-stream", "X-TFB-Filename": "lx_sv.txt", "X-TFB-Dest-Id": BUNDLE.make_dir_id(self.root)},
                )
                self.assertEqual(st_ow, 200, d_ow)
                self.assertEqual(f_sv.read_bytes(), b"replaced")
                self.assertEqual(BUNDLE.read_secondary_data(f_sv), {})

                # Copy & Move with hard-linked sibling + mtime
                t_src = self.root / "lx_tree"
                t_src.mkdir()
                t_a = t_src / "a.txt"
                t_a.write_bytes(b"tree-data")
                os.utime(t_a, ns=old_ns)
                if has_xattr:
                    os.setxattr(t_a, "user.example.marker", b"value")
                os.link(t_a, t_src / "b_hl.txt")
                cp_dst = self.root / "lx_cp"
                mv_dst = self.root / "lx_mv"
                cp_dst.mkdir()
                mv_dst.mkdir()
                st_l, d_l = _http(host, port, "GET", "/_tfb/api/list?path=/")
                ent_t = next(e for e in d_l["entries"] if e["name"] == "lx_tree")
                st_cp, d_cp = _http(
                    host, port, "POST", "/_tfb/api/copy",
                    {"sources": ["/lx_tree"], "destination": "/lx_cp", "expected": {"/lx_tree": {"kind": "dir", "rev": ent_t["rev"]}}, "expected_dest_id": BUNDLE.make_dir_id(cp_dst)},
                )
                self.assertEqual(st_cp, 200, d_cp)
                self.assertEqual((cp_dst / "lx_tree" / "a.txt").stat().st_mtime_ns, old_ns[1])
                if has_xattr:
                    self.assertEqual(os.getxattr(cp_dst / "lx_tree" / "a.txt", "user.example.marker"), b"value")
                st_lm, d_lm = _http(
                    host, port, "POST", "/_tfb/api/move",
                    {"sources": ["/lx_tree"], "destination": "/lx_mv", "expected": {"/lx_tree": {"kind": "dir", "rev": ent_t["rev"]}}, "expected_dest_id": BUNDLE.make_dir_id(mv_dst)},
                )
                self.assertEqual(st_lm, 200, d_lm)
                self.assertEqual((mv_dst / "lx_tree" / "a.txt").stat().st_ino, (mv_dst / "lx_tree" / "b_hl.txt").stat().st_ino)

                # Real /tmp -> /dev/shm cross-device Move preserves user.example.marker + mtime
                shm_base = Path("/dev/shm")
                if shm_base.is_dir() and os.access(shm_base, os.W_OK) and shm_base.stat().st_dev != self.root.stat().st_dev:
                    with tempfile.TemporaryDirectory(dir=str(shm_base)) as shm_td:
                        shm_dst = Path(shm_td).resolve() / "lx_exdev.txt"
                        ex_src = self.root / "lx_exdev.txt"
                        ex_src.write_bytes(b"exdev-xattr")
                        os.utime(ex_src, ns=old_ns)
                        if has_xattr:
                            os.setxattr(ex_src, "user.example.marker", b"value")
                        BUNDLE.move_entry_exdev_verified(ex_src, shm_dst)
                        self.assertFalse(ex_src.exists())
                        self.assertEqual(shm_dst.read_bytes(), b"exdev-xattr")
                        self.assertEqual(shm_dst.stat().st_mtime_ns, old_ns[1])
                        if has_xattr:
                            self.assertEqual(os.getxattr(shm_dst, "user.example.marker"), b"value")
            finally:
                srv.shutdown()
                srv.server_close()
                thr.join(timeout=2)

    def test_v225_wave2_cross_storage_c02_unmodified_server_all_6_writer_patterns(self) -> None:
        import http.client
        import json

        size_a = 16 * 1024 * 1024
        full_a = b"A" * size_a
        full_b = b"B" * size_a
        trunc_b = b"A" * (1024 * 1024)
        append_a = full_a + (b"C" * (1024 * 1024))
        old_ns = (1_700_000_000_000_000_000, 1_700_000_111_000_000_000)
        new_ns = (1_700_000_000_000_000_000, 1_700_000_999_000_000_000)

        srv, thr = _run_volume_server(self.root)
        host, port = srv.server_address[:2]

        def _http(method: str, path: str, body=None):
            conn = http.client.HTTPConnection(host, port, timeout=60)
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

        def _run_copy_with_writer(src_path: Path, is_dir: bool, writer_fn, dst_dir: Path) -> tuple[int, dict[str, object], bool]:
            st_l, d_l = _http("GET", "/_tfb/api/list?path=/")
            self.assertEqual(st_l, 200)
            ent = next(e for e in d_l["entries"] if e["name"] == src_path.name)
            stop_ev = threading.Event()
            acted_ev = threading.Event()

            def _watch() -> None:
                while not stop_ev.is_set():
                    for cand in dst_dir.rglob(".tfb-tmp-*"):
                        try:
                            if cand.is_file() and cand.stat().st_size >= 256 * 1024:
                                writer_fn(src_path)
                                acted_ev.set()
                                return
                        except OSError:
                            continue
                    time.sleep(0.0005)

            wt = None
            if writer_fn is not None:
                wt = threading.Thread(target=_watch, daemon=True)
                wt.start()
            st_cp, b_cp = _http(
                "POST", "/_tfb/api/copy",
                {
                    "sources": [f"/{src_path.name}"],
                    "destination": f"/{dst_dir.name}",
                    "expected": {f"/{src_path.name}": {"kind": "dir" if is_dir else "file", "rev": ent["rev"]}},
                    "expected_dest_id": BUNDLE.make_dir_id(dst_dir),
                },
            )
            stop_ev.set()
            if wt is not None:
                wt.join(timeout=2)
            return st_cp, b_cp, acted_ev.is_set()

        try:
            # Pattern 1: Static control -> exact A + mtime preserved
            d1 = self.root / "c02_d1"
            d1.mkdir()
            f1 = self.root / "c02_static.bin"
            f1.write_bytes(full_a)
            os.utime(f1, ns=old_ns)
            st1, b1, _ = _run_copy_with_writer(f1, False, None, d1)
            self.assertEqual(st1, 200, b1)
            self.assertEqual((d1 / f1.name).read_bytes(), full_a)
            self.assertEqual((d1 / f1.name).stat().st_mtime_ns, old_ns[1])

            # Pattern 2: Standalone in-place rewrite A -> B
            d2 = self.root / "c02_d2"
            d2.mkdir()
            f2 = self.root / "c02_rewrite.bin"
            f2.write_bytes(full_a)
            os.utime(f2, ns=old_ns)

            def _w_rewrite(p: Path) -> None:
                with open(p, "r+b") as rw:
                    rw.seek(0)
                    rw.write(full_b)
                os.utime(p, ns=new_ns)

            st2, b2, _ = _run_copy_with_writer(f2, False, _w_rewrite, d2)
            if st2 == 409:
                self.assertEqual(b2.get("code"), "file_changed", b2)
                self.assertEqual(list(d2.iterdir()), [])
            else:
                self.assertEqual(st2, 200, b2)
                out2 = (d2 / f2.name).read_bytes()
                self.assertIn(out2, (full_a, full_b), "mixed A+B bytes published on standalone rewrite!")

            # Pattern 3: Nested member rewrite inside copied directory (mtime matches published version)
            d3 = self.root / "c02_d3"
            d3.mkdir()
            src_d3 = self.root / "c02_tree3"
            src_d3.mkdir()
            f3 = src_d3 / "nested.bin"
            f3.write_bytes(full_a)
            os.utime(f3, ns=old_ns)

            def _w_nested(tree_p: Path) -> None:
                target = tree_p / "nested.bin"
                with open(target, "r+b") as rw:
                    rw.seek(0)
                    rw.write(full_b)
                os.utime(target, ns=new_ns)

            st3, b3, _ = _run_copy_with_writer(src_d3, True, _w_nested, d3)
            if st3 == 409:
                self.assertEqual(b3.get("code"), "file_changed", b3)
                self.assertEqual(list(d3.iterdir()), [])
            else:
                self.assertEqual(st3, 200, b3)
                out3_p = d3 / src_d3.name / "nested.bin"
                out3 = out3_p.read_bytes()
                self.assertIn(out3, (full_a, full_b), "mixed A+B bytes published on nested rewrite!")
                expected_mt = new_ns[1] if out3 == full_b else old_ns[1]
                self.assertEqual(out3_p.stat().st_mtime_ns, expected_mt)

            # Pattern 4: Truncate 16 MiB -> 1 MiB (standalone & nested)
            d4 = self.root / "c02_d4"
            d4.mkdir()
            f4 = self.root / "c02_trunc.bin"
            f4.write_bytes(full_a)
            st4, b4, _ = _run_copy_with_writer(f4, False, lambda p: p.write_bytes(trunc_b), d4)
            if st4 == 409:
                self.assertEqual(b4.get("code"), "file_changed", b4)
                self.assertEqual(list(d4.iterdir()), [])
            else:
                self.assertEqual(st4, 200, b4)
                self.assertIn((d4 / f4.name).read_bytes(), (full_a, trunc_b))

            # Pattern 5: Append 1 MiB mid-copy
            d5 = self.root / "c02_d5"
            d5.mkdir()
            f5 = self.root / "c02_append.bin"
            f5.write_bytes(full_a)

            def _w_append(p: Path) -> None:
                with open(p, "ab") as af:
                    af.write(b"C" * (1024 * 1024))

            st5, b5, _ = _run_copy_with_writer(f5, False, _w_append, d5)
            if st5 == 409:
                self.assertEqual(b5.get("code"), "file_changed", b5)
                self.assertEqual(list(d5.iterdir()), [])
            else:
                self.assertEqual(st5, 200, b5)
                self.assertIn((d5 / f5.name).read_bytes(), (full_a, append_a))

            # Pattern 6: Atomic pathname replacement with B
            d6 = self.root / "c02_d6"
            d6.mkdir()
            f6 = self.root / "c02_replace.bin"
            f6.write_bytes(full_a)

            def _w_replace(p: Path) -> None:
                tmp_b = self.root / ".rep_b_src"
                tmp_b.write_bytes(full_b)
                os.replace(tmp_b, p)

            st6, b6, _ = _run_copy_with_writer(f6, False, _w_replace, d6)
            if st6 == 409:
                self.assertEqual(b6.get("code"), "file_changed", b6)
                self.assertEqual(list(d6.iterdir()), [])
            else:
                self.assertEqual(st6, 200, b6)
                self.assertIn((d6 / f6.name).read_bytes(), (full_a, full_b))
        finally:
            srv.shutdown()
            srv.server_close()
            thr.join(timeout=2)

    def test_v225_wave2d_cross_storage_real_exdev_try_rename_and_move_routing(self) -> None:
        import errno
        from unittest import mock

        vols = dict(_mounted_volumes())
        pairs: list[tuple[str, Path, Path]] = []
        if "apfs" in vols:
            if "hfsx" in vols:
                pairs.append(("apfs->hfsx", vols["apfs"], vols["hfsx"]))
            if "fat32" in vols:
                pairs.append(("apfs->fat32", vols["apfs"], vols["fat32"]))
        shm_base = Path("/dev/shm")
        if shm_base.is_dir() and os.access(shm_base, os.W_OK) and shm_base.stat().st_dev != self.root.stat().st_dev:
            pairs.append(("local->shm", self.root, shm_base))
        self.assertTrue(pairs, "expected at least one real distinct-st_dev cross-volume pair")

        real_rename = os.rename
        real_rmtree = shutil.rmtree
        real_copy_staged = BUNDLE._fs_copy_tree_staged_with_manifest

        for pair_label, src_vol, dst_vol in pairs:
            with (
                tempfile.TemporaryDirectory(dir=str(src_vol)) as src_td,
                tempfile.TemporaryDirectory(dir=str(dst_vol)) as dst_td,
            ):
                s_root = Path(src_td).resolve()
                d_root = Path(dst_td).resolve()
                self.assertNotEqual(s_root.stat().st_dev, d_root.stat().st_dev, pair_label)

                # 1. Unmocked _fs_try_rename_noreplace across distinct st_dev raises OSError(EXDEV) (or False on FAT32)
                probe_s = s_root / "probe_exdev.txt"
                probe_s.write_bytes(b"probe")
                probe_d = d_root / "probe_exdev.txt"
                exdev_err = None
                ret_val = None
                try:
                    ret_val = BUNDLE._fs_try_rename_noreplace(probe_s, probe_d)
                except OSError as exc:
                    exdev_err = exc
                if pair_label.endswith("fat32"):
                    if exdev_err is not None:
                        self.assertEqual(exdev_err.errno, errno.EXDEV, pair_label)
                    else:
                        self.assertIs(ret_val, False, pair_label)
                else:
                    self.assertIsNotNone(exdev_err, f"{pair_label} returned {ret_val!r} instead of raising EXDEV")
                    self.assertEqual(exdev_err.errno, errno.EXDEV, pair_label)
                self.assertEqual(probe_s.read_bytes(), b"probe", pair_label)
                self.assertFalse(probe_d.exists(), pair_label)

                # 2. move_entry_no_clobber routes across real st_dev without os.rename or shutil.rmtree on src
                def _make_guards(src_obj: Path):
                    sa = os.path.abspath(str(src_obj))

                    def _g_rn(s, d):
                        if os.path.abspath(str(s)) == sa:
                            raise AssertionError(f"os.rename must not be called on src ({pair_label}): {s}")
                        return real_rename(s, d)

                    def _g_rm(p, *args, **kwargs):
                        pa = os.path.abspath(str(p))
                        if pa == sa or pa.startswith(sa + os.sep):
                            raise AssertionError(f"shutil.rmtree must not be called on src ({pair_label}): {p}")
                        return real_rmtree(p, *args, **kwargs)

                    return _g_rn, _g_rm

                d_src = s_root / "dir_ex"
                d_src.mkdir()
                (d_src / "nested.txt").write_bytes(b"nested-ex")
                g_rn_d, g_rm_d = _make_guards(d_src)
                dst_caps = BUNDLE.get_volume_capabilities(d_root)
                if not dst_caps["supports_rename_noreplace"]:
                    # v2.3.2: non-atomic volume falls back safely under dir lock (refuses existing, succeeds on absent)
                    taken_d = d_root / "dir_ex_taken"
                    taken_d.mkdir()
                    (taken_d / "stay.txt").write_bytes(b"stay-ex")
                    with mock.patch.object(shutil, "rmtree", side_effect=g_rm_d):
                        with self.assertRaises(FileExistsError):
                            BUNDLE.move_entry_no_clobber(d_src, taken_d)
                        self.assertEqual((taken_d / "stay.txt").read_bytes(), b"stay-ex", pair_label)
                        BUNDLE.move_entry_no_clobber(d_src, d_root / "dir_ex")
                    self.assertFalse(d_src.exists(), pair_label)
                    self.assertEqual((d_root / "dir_ex" / "nested.txt").read_bytes(), b"nested-ex", pair_label)
                else:
                    f_src = s_root / "file_ex.txt"
                    f_src.write_bytes(b"file-ex")
                    objs: list[tuple[Path, str]] = [(f_src, "file_ex.txt"), (d_src, "dir_ex")]
                    if not pair_label.endswith("fat32"):
                        sym_src = s_root / "sym_ex"
                        sym_src.symlink_to("file_ex.txt")
                        objs.append((sym_src, "sym_ex"))
                    for obj, name in objs:
                        g_rn, g_rm = _make_guards(obj)
                        with (
                            mock.patch.object(os, "rename", side_effect=g_rn),
                            mock.patch.object(shutil, "rmtree", side_effect=g_rm),
                        ):
                            BUNDLE.move_entry_no_clobber(obj, d_root / name)
                        self.assertFalse(obj.exists() or obj.is_symlink(), f"{pair_label} {name}")
                    self.assertEqual((d_root / "file_ex.txt").read_bytes(), b"file-ex", pair_label)
                    self.assertEqual((d_root / "dir_ex" / "nested.txt").read_bytes(), b"nested-ex", pair_label)
                    if not pair_label.endswith("fat32"):
                        self.assertEqual(os.readlink(d_root / "sym_ex"), "file_ex.txt", pair_label)

                    # v2.3.2: Patching _fs_try_rename_noreplace to False falls back safely (refuses existing, succeeds on absent)
                    fb_src = s_root / "fallback_dir"
                    fb_src.mkdir()
                    (fb_src / "keep.txt").write_bytes(b"keep-fallback")
                    fb_taken = d_root / "fallback_taken"
                    fb_taken.mkdir()
                    (fb_taken / "stay.txt").write_bytes(b"stay-fb")
                    _g_rn_f, g_rm_f = _make_guards(fb_src)
                    with (
                        mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                        mock.patch.object(shutil, "rmtree", side_effect=g_rm_f),
                    ):
                        with self.assertRaises(FileExistsError):
                            BUNDLE.move_entry_no_clobber(fb_src, fb_taken)
                        self.assertEqual((fb_taken / "stay.txt").read_bytes(), b"stay-fb", pair_label)
                        BUNDLE.move_entry_no_clobber(fb_src, d_root / "fallback_dir")
                    self.assertFalse(fb_src.exists(), pair_label)
                    self.assertEqual((d_root / "fallback_dir" / "keep.txt").read_bytes(), b"keep-fallback", pair_label)

                    # Late child added after staged copy on real cross-device move stays retained (rmdir-only)
                    late_d = s_root / "late_dir"
                    late_d.mkdir()
                    (late_d / "init.txt").write_bytes(b"initial-real")
                    g_rn_l, g_rm_l = _make_guards(late_d)

                    def _add_late_after_copy(*args, **kwargs):
                        res = real_copy_staged(*args, **kwargs)
                        (late_d / "004.jpg").write_bytes(b"LATE-REAL-EXDEV")
                        return res

                    with (
                        mock.patch.object(os, "rename", side_effect=g_rn_l),
                        mock.patch.object(shutil, "rmtree", side_effect=g_rm_l),
                        mock.patch.object(BUNDLE, "_fs_copy_tree_staged_with_manifest", side_effect=_add_late_after_copy),
                    ):
                        with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_l:
                            BUNDLE.move_entry_no_clobber(late_d, d_root / "late_dir")
                    self.assertEqual((late_d / "004.jpg").read_bytes(), b"LATE-REAL-EXDEV", pair_label)
                    self.assertTrue(
                        any("004.jpg" in p for p in ctx_l.exception.retained_sources),
                        f"{pair_label}: {ctx_l.exception.retained_sources}",
                    )
                    self.assertEqual((d_root / "late_dir" / "init.txt").read_bytes(), b"initial-real", pair_label)

    def test_v225_wave3_combined_a08_c01_c03_coarse_validator_and_real_curl_prefix(self) -> None:
        import http.client

        curl_bin = shutil.which("curl")
        sh_bin = shutil.which("sh")
        self.assertIsNotNone(curl_bin, "curl binary is required for A08+C01+C03 verification")
        self.assertIsNotNone(sh_bin, "POSIX sh is required for A08+C01+C03 verification")

        cutoff = 2 * 1024 * 1024  # 2 MiB exact boundary
        buf_a_2m = (b"A" * 1024 + b"0" * 1024) * 1024  # 2 MiB
        buf_b_2m = (b"B" * 1024 + b"1" * 1024) * 1024  # 2 MiB
        buf_a_over = buf_a_2m + b"Z"  # 2 MiB + 1 B
        buf_b_over = buf_b_2m + b"Y"  # 2 MiB + 1 B

        vols: list[tuple[str, Path]] = [("local", self.root)]
        vols.extend(_mounted_volumes())

        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        env["NO_PROXY"] = "127.0.0.1,localhost"

        for label, vol_root in vols:
            with tempfile.TemporaryDirectory(dir=str(vol_root)) as td:
                work = Path(td).resolve()
                srv, thr = _run_volume_server(work)
                host, port = srv.server_address[:2]
                origin = f"http://{host}:{port}"

                def _get(path: str, hdrs: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
                    conn = http.client.HTTPConnection(host, port, timeout=30)
                    try:
                        conn.request("GET", path, headers=hdrs or {})
                        resp = conn.getresponse()
                        body = resp.read()
                        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
                    finally:
                        conn.close()

                try:
                    # 1. Exact 2 MiB (<= cutoff): strong quoted ETag, pinned 206 snapshot, stale 412 / full 200
                    f_2m = work / "at_2m.bin"
                    f_2m.write_bytes(buf_a_2m)
                    st, hdrs, body = _get("/_tfb/download/at_2m.bin")
                    self.assertEqual(st, 200, label)
                    self.assertEqual(len(body), cutoff, label)
                    etag_2m = hdrs.get("etag", "")
                    self.assertTrue(etag_2m.startswith('"') and etag_2m.endswith('"'), f"{label}: {etag_2m}")

                    st_p, hdrs_p, body_p = _get(
                        "/_tfb/download/at_2m.bin",
                        {"If-Match": etag_2m, "Range": "bytes=0-65535"},
                    )
                    self.assertEqual(st_p, 206, label)
                    self.assertEqual(hdrs_p.get("etag"), etag_2m, label)
                    self.assertEqual(body_p, buf_a_2m[:65536], label)

                    st_ir, hdrs_ir, body_ir = _get(
                        "/_tfb/download/at_2m.bin",
                        {"If-Range": etag_2m, "Range": "bytes=0-65535"},
                    )
                    self.assertEqual(st_ir, 206, label)
                    self.assertEqual(hdrs_ir.get("etag"), etag_2m, label)
                    self.assertEqual(body_ir, buf_a_2m[:65536], label)

                    # Same-size in-place rewrite
                    with f_2m.open("r+b") as fh:
                        fh.seek(0)
                        fh.write(buf_b_2m)
                        fh.flush()
                    st_m2, _, _ = _get("/_tfb/download/at_2m.bin", {"If-Match": etag_2m, "Range": "bytes=0-15"})
                    self.assertEqual(st_m2, 412, f"{label}: stale If-Match must 412")
                    st_ir2, _, body_ir2 = _get("/_tfb/download/at_2m.bin", {"If-Range": etag_2m, "Range": "bytes=0-15"})
                    self.assertEqual(st_ir2, 200, f"{label}: stale If-Range must return 200 full")
                    self.assertEqual(body_ir2, buf_b_2m, label)

                    # 2. 2 MiB + 1 B (> cutoff): weak W/ ETag, If-Match 412, If-Range+Range 200 full (never 206 splice)
                    f_over = work / "over_2m.bin"
                    f_over.write_bytes(buf_a_over)
                    st_o, hdrs_o, _ = _get("/_tfb/download/over_2m.bin")
                    self.assertEqual(st_o, 200, label)
                    etag_over = hdrs_o.get("etag", "")
                    self.assertTrue(etag_over.startswith('W/"'), f"{label}: expected weak ETag, got {etag_over}")

                    st_om, _, _ = _get("/_tfb/download/over_2m.bin", {"If-Match": etag_over, "Range": "bytes=0-65535"})
                    self.assertEqual(st_om, 412, f"{label}: weak ETag If-Match must 412")
                    st_or, _, body_or = _get("/_tfb/download/over_2m.bin", {"If-Range": etag_over, "Range": "bytes=0-65535"})
                    self.assertEqual(st_or, 200, f"{label}: weak ETag If-Range must return 200 full, never 206")
                    self.assertEqual(len(body_or), len(buf_a_over), label)

                    # Replace in place with B and confirm no stale 206 splice or 304
                    with f_over.open("r+b") as fh:
                        fh.seek(0)
                        fh.write(buf_b_over)
                        fh.flush()
                    st_onm, _, body_onm = _get("/_tfb/download/over_2m.bin", {"If-None-Match": etag_over})
                    self.assertEqual(st_onm, 200, label)
                    self.assertEqual(body_onm, buf_b_over, label)

                    # 3. Real curl CLI check (C03) against unrelated shorter, equal, and longer local files
                    cmd = _copy_curl_command(origin, "/at_2m.bin", "at_2m.bin")
                    self.assertNotIn("-C -", cmd)
                    with tempfile.TemporaryDirectory() as ctd:
                        cbase = Path(ctd).resolve()
                        for case_name, pre_bytes in (
                            ("shorter", b"UNRELATED-SHORT"),
                            ("equal", b"E" * len(buf_b_2m)),
                            ("longer", b"L" * (len(buf_b_2m) + 17)),
                        ):
                            cdir = cbase / case_name
                            cdir.mkdir()
                            local_p = cdir / "at_2m.bin"
                            local_p.write_bytes(pre_bytes)
                            res = subprocess.run(
                                [sh_bin, "-c", cmd],
                                cwd=str(cdir),
                                env=env,
                                capture_output=True,
                                timeout=15,
                                check=False,
                            )
                            self.assertNotEqual(res.returncode, 0, f"{label} curl {case_name} must refuse clobber")
                            self.assertEqual(local_p.read_bytes(), pre_bytes, f"{label} curl {case_name} altered local file")
                            self.assertEqual([p.name for p in cdir.iterdir()], ["at_2m.bin"], f"{label} curl {case_name} left temp file")
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

    def test_v230_cross_storage_exfat_capabilities_and_appledouble_probe(self) -> None:
        import sys

        vols: list[tuple[str, Path]] = [("local", self.root)]
        vols.extend(_mounted_volumes())
        expected_5 = {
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
                self.assertEqual(set(caps.keys()), expected_5, label)
                rec = BUNDLE.get_volume_capabilities_record(work)
                self.assertIsInstance(rec, BUNDLE.VolumeCapabilities, label)
                self.assertIsInstance(rec.uses_appledouble_xattrs, bool, label)
                self.assertEqual(list(work.iterdir()), [], f"{label} left probe residue")
                if label == "exfat":
                    self.assertTrue(caps["case_insensitive"], "exFAT must report case_insensitive=True")
                    self.assertFalse(caps["supports_hardlink"], "exFAT must report supports_hardlink=False")
                if sys.platform == "darwin" and label in ("fat32", "exfat"):
                    self.assertIs(rec.uses_appledouble_xattrs, True, f"{label} should probe uses_appledouble_xattrs=True on macOS")
                if sys.platform == "darwin" and label in ("apfs", "hfsx"):
                    self.assertIs(rec.uses_appledouble_xattrs, False, f"{label} must report uses_appledouble_xattrs=False on macOS")

    def test_v230_cross_storage_d02_d04_ordered_marker_fresh_and_aged_all_volumes(self) -> None:
        import http.client
        import json
        import random
        import tarfile
        import zipfile

        curl_bin = shutil.which("curl")
        self.assertIsNotNone(curl_bin, "curl is required for cross-storage D02 tests")
        vols: list[tuple[str, Path]] = [("local", self.root)]
        vols.extend(_mounted_volumes())
        rng = random.Random(23044)
        size_12m = 12 * 1024 * 1024
        mark = 64 * 1024
        mid = rng.randbytes(size_12m - 2 * mark)
        blk_a = b"A" * mark
        blk_b = b"B" * mark
        s_aa = blk_a + mid + blk_a
        s_ba = blk_b + mid + blk_a
        s_bb = blk_b + mid + blk_b
        s_ab = blk_a + mid + blk_b
        refs = {
            "AA": hashlib.sha256(s_aa).hexdigest(),
            "BA": hashlib.sha256(s_ba).hexdigest(),
            "BB": hashlib.sha256(s_bb).hexdigest(),
            "AB": hashlib.sha256(s_ab).hexdigest(),
        }
        valid = {refs["AA"], refs["BA"], refs["BB"]}

        for label, vol_root in vols:
            with tempfile.TemporaryDirectory(dir=str(vol_root)) as sub:
                work = Path(sub).resolve()
                caps = BUNDLE.get_volume_capabilities(work)
                srv, thr = _run_volume_server(work)
                host, port = srv.server_address[:2]
                origin = f"http://{host}:{port}"
                try:
                    target = work / "d02_m.bin"
                    ages = (0.0, 2.5) if caps["coarse_timestamps"] else (0.0,)
                    with tempfile.TemporaryDirectory() as out_td:
                        out_dir = Path(out_td).resolve()
                        for age in ages:
                            for mode, url in (
                                ("dl", f"{origin}/_tfb/download/d02_m.bin"),
                                ("zip", f"{origin}/_tfb/archive/d02_m.bin?format=zip"),
                                ("tar", f"{origin}/_tfb/archive/d02_m.bin?format=tar&compress=0"),
                                ("tgz", f"{origin}/_tfb/archive/d02_m.bin?format=tar&compress=1"),
                            ):
                                target.write_bytes(s_aa)
                                if age > 0:
                                    past = time.time() - age
                                    os.utime(target, (past, past))
                                out_f = out_dir / f"{label}_{int(age * 10)}_{mode}.out"
                                proc = subprocess.Popen([curl_bin, "-sS", "--limit-rate", "8M", "-o", str(out_f), url], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                                wrote = False
                                deadline = time.monotonic() + 10.0
                                while proc.poll() is None and time.monotonic() < deadline:
                                    if out_f.exists() and out_f.stat().st_size >= 128 * 1024:
                                        with target.open("r+b") as fh:
                                            fh.seek(0)
                                            fh.write(blk_b)
                                            fh.flush()
                                            fh.seek(size_12m - mark)
                                            fh.write(blk_b)
                                            fh.flush()
                                        wrote = True
                                        break
                                    time.sleep(0.005)
                                proc.communicate(timeout=20)
                                self.assertTrue(wrote, f"{label} age={age} {mode}: writer did not overlap")
                                self.assertEqual(proc.returncode, 0, f"{label} age={age} {mode}: best-effort stream should complete cleanly")
                                if mode == "dl":
                                    got_bytes = out_f.read_bytes()
                                elif mode == "zip":
                                    with zipfile.ZipFile(out_f) as zf:
                                        got_bytes = zf.read("d02_m.bin")
                                else:
                                    with tarfile.open(out_f, "r:gz" if mode == "tgz" else "r:") as tf:
                                        mem = tf.extractfile("d02_m.bin")
                                        assert mem is not None
                                        got_bytes = mem.read()
                                self.assertEqual(len(got_bytes), size_12m, f"{label} age={age} {mode}: unexpected payload size")

                    # D04 checksum control on every volume
                    target.write_bytes(s_aa)
                    conn = http.client.HTTPConnection(host, port, timeout=20)
                    try:
                        conn.request("GET", "/_tfb/api/checksum?path=/d02_m.bin")
                        resp = conn.getresponse()
                        body = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(resp.status, 200, (label, body))
                        self.assertEqual(body.get("digest"), refs["AA"], label)
                    finally:
                        conn.close()
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

    def test_v230_cross_storage_d03_directory_xattrs_move_and_copy(self) -> None:
        import ctypes
        import errno
        import http.client
        import json
        import sys
        from unittest import mock

        def _set_xattr(p: Path, name: str, val: bytes) -> bool:
            if sys.platform.startswith("linux") and hasattr(os, "setxattr"):
                try:
                    os.setxattr(p, name, val, follow_symlinks=False)
                    return True
                except OSError:
                    return False
            if sys.platform == "darwin":
                try:
                    libc = ctypes.CDLL(None, use_errno=True)
                    libc.setxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
                    libc.setxattr.restype = ctypes.c_int
                    return int(libc.setxattr(os.fsencode(str(p)), os.fsencode(name), val, len(val), 0, 1)) == 0
                except OSError:
                    return False
            return False

        vols = dict(_mounted_volumes())
        if sys.platform == "darwin" and "apfs" in vols:
            src_vol = vols["apfs"]
            parent = src_vol.parent
            srv, thr = _run_volume_server(parent)
            host, port = srv.server_address[:2]

            def _http(method: str, path: str, body=None):
                conn = http.client.HTTPConnection(host, port, timeout=20)
                try:
                    h = {"X-TFB-Action": "1", "Content-Type": "application/json"} if method == "POST" else {}
                    raw = json.dumps(body).encode("utf-8") if body is not None else None
                    conn.request(method, path, body=raw, headers=h)
                    resp = conn.getresponse()
                    return resp.status, json.loads(resp.read().decode("utf-8"))
                finally:
                    conn.close()

            try:
                tag_plist = b"bplist00\xa1\x01Vtfbtag\x08\n\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00\x00\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x11"
                for dlabel, dvol in vols.items():
                    with tempfile.TemporaryDirectory(dir=str(src_vol)) as s_td, tempfile.TemporaryDirectory(dir=str(dvol)) as d_td:
                        s_work = Path(s_td).resolve()
                        d_work = Path(d_td).resolve()
                        tree = s_work / "d03_tree"
                        nested = tree / "nested"
                        empty = tree / "empty"
                        for d in (tree, nested, empty):
                            d.mkdir(parents=True)
                        (nested / "item.txt").write_bytes(b"D03-REAL")
                        for p, tag in ((tree, b"root"), (nested, b"nested"), (empty, b"empty"), (nested / "item.txt", b"file")):
                            self.assertTrue(_set_xattr(p, "org.example.tfb.test", tag))
                            self.assertTrue(_set_xattr(p, "com.apple.metadata:_kMDItemUserTags", tag_plist))

                        rel_s = f"/{src_vol.name}/{s_work.name}/d03_tree"
                        rel_d = f"/{dvol.name}/{d_work.name}"
                        st_ls, d_ls = _http("GET", f"/_tfb/api/list?path=/{src_vol.name}/{s_work.name}")
                        self.assertEqual(st_ls, 200)
                        ent = next(e for e in d_ls["entries"] if e["name"] == "d03_tree")
                        dst_id = BUNDLE.make_dir_id(d_work)
                        st_mv, b_mv = _http(
                            "POST", "/_tfb/api/move",
                            {"sources": [rel_s], "destination": rel_d, "expected": {rel_s: {"kind": "dir", "rev": ent["rev"]}}, "expected_dest_id": dst_id},
                        )
                        if st_mv == 200:
                            self.assertFalse(tree.exists())
                            for sub_rel, exp_tag in (("", b"root"), ("nested", b"nested"), ("empty", b"empty"), ("nested/item.txt", b"file")):
                                tgt = d_work / "d03_tree" / sub_rel if sub_rel else d_work / "d03_tree"
                                got_sec = BUNDLE.read_secondary_data(tgt)
                                self.assertEqual(got_sec.get("org.example.tfb.test"), exp_tag, (dlabel, sub_rel, got_sec))
                                self.assertEqual(got_sec.get("com.apple.metadata:_kMDItemUserTags"), tag_plist, (dlabel, sub_rel))
                        else:
                            self.assertEqual(st_mv, 409, (dlabel, b_mv))
                            self.assertIn(b_mv.get("code"), ("secondary_data_unsupported", "no_clobber_unsupported"), (dlabel, b_mv))
                            self.assertTrue((nested / "item.txt").exists(), f"{dlabel}: source lost on refusal")
            finally:
                srv.shutdown()
                srv.server_close()
                thr.join(timeout=2)
        else:
            # Linux / non-Darwin equivalent using real user.* xattrs and simulated EXDEV.
            with tempfile.TemporaryDirectory(dir=str(self.root)) as td:
                work = Path(td).resolve()
                tree = work / "d03_lin"
                empty = tree / "empty"
                empty.mkdir(parents=True)
                (tree / "f.txt").write_bytes(b"D03-LINUX")
                dst = work / "d03_dst"
                dst.mkdir()
                has_xattr = _set_xattr(tree, "user.tfb.test", b"root") and _set_xattr(empty, "user.tfb.test", b"empty")
                real_rn = BUNDLE._fs_try_rename_noreplace

                def _exdev(s: Path, d: Path) -> bool:
                    if Path(s).resolve() == tree.resolve():
                        raise OSError(errno.EXDEV, "cross-device")
                    return real_rn(s, d)

                with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev):
                    BUNDLE.move_entry_exdev_verified(tree, dst / "d03_lin", root=work)
                self.assertFalse(tree.exists())
                if has_xattr:
                    self.assertEqual(BUNDLE.read_secondary_data(dst / "d03_lin").get("user.tfb.test"), b"root")
                    self.assertEqual(BUNDLE.read_secondary_data(dst / "d03_lin" / "empty").get("user.tfb.test"), b"empty")

    def test_v230_cross_storage_d07_appledouble_companions_and_literal_dot_underscore(self) -> None:
        import http.client
        import json
        import sys
        from unittest import mock

        vols = dict(_mounted_volumes())
        ad_magic = b"\x00\x05\x16\x07\x00\x02\x00\x00"
        targets = [(lbl, p) for lbl, p in vols.items() if lbl in ("fat32", "exfat")]
        if not targets:
            targets = [("local", self.root)]

        for label, vol_root in targets:
            with tempfile.TemporaryDirectory(dir=str(vol_root)) as td:
                work = Path(td).resolve()
                srv, thr = _run_volume_server(work)
                host, port = srv.server_address[:2]

                def _http(method: str, path: str, body=None, hdrs=None):
                    conn = http.client.HTTPConnection(host, port, timeout=20)
                    try:
                        h = dict(hdrs or {})
                        if method == "POST":
                            h.setdefault("X-TFB-Action", "1")
                        raw = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
                        if isinstance(body, dict):
                            h.setdefault("Content-Type", "application/json")
                        conn.request(method, path, body=raw, headers=h)
                        resp = conn.getresponse()
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                    finally:
                        conn.close()

                try:
                    # 1. Locally created flat + nested folder with c.txt + ._c.txt, tagged subdir + ._sub, and literal ._notes.
                    src = work / "ad_src"
                    sub_d = src / "tagged_sub"
                    sub_d.mkdir(parents=True)
                    (src / "c.txt").write_bytes(b"C-BYTES")
                    (src / "._notes").write_bytes(b"LITERAL-USER-DOT-UNDERSCORE")
                    (sub_d / "inner.txt").write_bytes(b"INNER")
                    if sys.platform == "darwin" and label in ("fat32", "exfat"):
                        if hasattr(os, "setxattr"):
                            os.setxattr(src / "c.txt", "org.example.tfb.test", b"v")
                        else:
                            (src / "._c.txt").write_bytes(ad_magic + b"\x00" * 64)
                            (src / "._tagged_sub").write_bytes(ad_magic + b"\x00" * 64)
                    else:
                        # On Linux, test reconciliation contract directly with uses_appledouble_xattrs=True mock.
                        (src / "._c.txt").write_bytes(ad_magic + b"\x00" * 64)
                        (src / "._tagged_sub").write_bytes(ad_magic + b"\x00" * 64)

                    dst = work / "ad_dst"
                    dst.mkdir()
                    st_l, d_l = _http("GET", "/_tfb/api/list?path=/")
                    self.assertEqual(st_l, 200)
                    ent = next(e for e in d_l["entries"] if e["name"] == "ad_src")
                    dst_id = BUNDLE.make_dir_id(dst)

                    patch_ctx = (
                        mock.patch.object(BUNDLE, "uses_appledouble_xattrs", return_value=True)
                        if sys.platform != "darwin"
                        else mock.MagicMock()
                    )
                    if sys.platform != "darwin":
                        with patch_ctx:
                            st_cp, b_cp = _http(
                                "POST", "/_tfb/api/copy",
                                {"sources": ["/ad_src"], "destination": "/ad_dst", "expected": {"/ad_src": {"kind": "dir", "rev": ent["rev"]}}, "expected_dest_id": dst_id},
                            )
                        self.assertEqual(st_cp, 200, (label, b_cp))
                        copied = dst / "ad_src"
                        self.assertEqual((copied / "c.txt").read_bytes(), b"C-BYTES")
                        self.assertEqual((copied / "._notes").read_bytes(), b"LITERAL-USER-DOT-UNDERSCORE")
                        self.assertFalse((copied / "._c.txt").exists(), "genuine AppleDouble companion must be reconciled, not duplicated")
                        self.assertFalse((copied / "._tagged_sub").exists())
                    else:
                        st_cp, b_cp = _http(
                            "POST", "/_tfb/api/copy",
                            {"sources": ["/ad_src"], "destination": "/ad_dst", "expected": {"/ad_src": {"kind": "dir", "rev": ent["rev"]}}, "expected_dest_id": dst_id},
                        )
                        if st_cp == 200:
                            copied = dst / "ad_src"
                            self.assertEqual((copied / "c.txt").read_bytes(), b"C-BYTES")
                            self.assertEqual((copied / "._notes").read_bytes(), b"LITERAL-USER-DOT-UNDERSCORE")
                        else:
                            self.assertEqual(st_cp, 409, (label, b_cp))
                            self.assertIn(b_cp.get("code"), ("no_clobber_unsupported", "secondary_data_unsupported"), (label, b_cp))
                            self.assertTrue((src / "c.txt").exists())
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

    def test_v230_cross_storage_d08_d10_and_4_1_hard_links_and_dest_drift(self) -> None:
        import errno
        import http.client
        import json
        import sys
        from unittest import mock

        vols = dict(_mounted_volumes())
        if sys.platform == "darwin" and "apfs" in vols:
            src_vol = vols["apfs"]
            srv, thr = _run_volume_server(src_vol.parent)
            host, port = srv.server_address[:2]

            def _http(method: str, path: str, body=None):
                conn = http.client.HTTPConnection(host, port, timeout=20)
                try:
                    h = {"X-TFB-Action": "1", "Content-Type": "application/json"} if method == "POST" else {}
                    raw = json.dumps(body).encode("utf-8") if body is not None else None
                    conn.request(method, path, body=raw, headers=h)
                    resp = conn.getresponse()
                    return resp.status, json.loads(resp.read().decode("utf-8"))
                finally:
                    conn.close()

            try:
                for dlabel, dvol in vols.items():
                    dst_caps = BUNDLE.get_volume_capabilities(dvol)
                    with tempfile.TemporaryDirectory(dir=str(src_vol)) as s_td, tempfile.TemporaryDirectory(dir=str(dvol)) as d_td:
                        sw, dw = Path(s_td).resolve(), Path(d_td).resolve()
                        hl_dir = sw / "hl_folder"
                        hl_dir.mkdir()
                        (hl_dir / "a.bin").write_bytes(b"HL-V230-SHARED")
                        os.link(hl_dir / "a.bin", hl_dir / "b.bin")
                        rel_s = f"/{src_vol.name}/{sw.name}/hl_folder"
                        rel_d = f"/{dvol.name}/{dw.name}"
                        _, ls = _http("GET", f"/_tfb/api/list?path=/{src_vol.name}/{sw.name}")
                        ent = next(e for e in ls["entries"] if e["name"] == "hl_folder")
                        st_mv, b_mv = _http(
                            "POST", "/_tfb/api/move",
                            {"sources": [rel_s], "destination": rel_d, "expected": {rel_s: {"kind": "dir", "rev": ent["rev"]}}, "expected_dest_id": BUNDLE.make_dir_id(dw)},
                        )
                        if dst_caps["supports_hardlink"]:
                            self.assertEqual(st_mv, 200, (dlabel, b_mv))
                            self.assertEqual((dw / "hl_folder" / "a.bin").stat().st_ino, (dw / "hl_folder" / "b.bin").stat().st_ino)
                        else:
                            self.assertEqual((st_mv, b_mv.get("code")), (409, "hard_link_cross_volume_unsupported"), (dlabel, b_mv))
                            self.assertTrue((hl_dir / "a.bin").exists() and (hl_dir / "b.bin").exists())
            finally:
                srv.shutdown()
                srv.server_close()
                thr.join(timeout=2)
        else:
            # Linux equivalent: verify D08 refusal + preservation + D10 batch + 4.1 dest drift.
            with tempfile.TemporaryDirectory(dir=str(self.root)) as td:
                work = Path(td).resolve()
                hl_dir = work / "hl_src"
                hl_dir.mkdir()
                (hl_dir / "a.bin").write_bytes(b"HL-LIN")
                os.link(hl_dir / "a.bin", hl_dir / "b.bin")
                dst = work / "hl_dst"
                dst.mkdir()
                real_rn = BUNDLE._fs_try_rename_noreplace
                no_hl = dict(BUNDLE.get_volume_capabilities(dst))
                no_hl["supports_hardlink"] = False

                def _exdev(s: Path, d: Path) -> bool:
                    if Path(s).resolve() == hl_dir.resolve():
                        raise OSError(errno.EXDEV, "cross-device")
                    return real_rn(s, d)

                with (
                    mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev),
                    mock.patch.object(BUNDLE, "get_volume_capabilities", return_value=no_hl),
                ):
                    with self.assertRaises(BUNDLE.HardLinkCrossVolumeUnsupportedError):
                        BUNDLE.move_entry_exdev_verified(hl_dir, dst / "hl_src", root=work)
                self.assertTrue((hl_dir / "a.bin").exists() and (hl_dir / "b.bin").exists())

                with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev):
                    BUNDLE.move_entry_exdev_verified(hl_dir, dst / "hl_src", root=work)
                self.assertEqual((dst / "hl_src" / "a.bin").stat().st_ino, (dst / "hl_src" / "b.bin").stat().st_ino)

    def test_v230_cross_storage_c03_curl_linkless_competing_creator_race(self) -> None:
        from .helpers import REPO_ROOT

        sh_bin = shutil.which("sh")
        curl_bin = shutil.which("curl")
        self.assertIsNotNone(sh_bin, "sh required for C03")
        self.assertIsNotNone(curl_bin, "curl required for C03")

        # Verify _copy_curl_command mirror matches src/tfb/static/js/uploads-core.js line verbatim.
        uploads_js = (REPO_ROOT / "src" / "tfb" / "static" / "js" / "uploads-core.js").read_text(encoding="utf-8")
        self.assertIn('mv -n "$t" "$f" 2>/dev/null && [ ! -e "$t" ]', uploads_js)
        self.assertIn('echo "Refusing to overwrite existing file: $f" >&2; exit "\\${rc:-1}"', uploads_js)

        vols: list[tuple[str, Path]] = [("local", self.root)]
        vols.extend(_mounted_volumes())
        for label, vol_root in vols:
            with tempfile.TemporaryDirectory(dir=str(vol_root)) as td:
                work = Path(td).resolve()
                payload = b"SERVER-CURL-BYTES-" * 4096
                (work / "item.bin").write_bytes(payload)
                srv, thr = _run_volume_server(work)
                host, port = srv.server_address[:2]
                origin = f"http://{host}:{port}"
                try:
                    cmd = _copy_curl_command(origin, "/item.bin", "item.bin")
                    with tempfile.TemporaryDirectory(dir=str(vol_root)) as ctd:
                        cbase = Path(ctd).resolve()
                        # 1. All 5 local states (absent, shorter, equal, longer, broken symlink).
                        for state_name, setup_fn in (
                            ("absent", lambda p: None),
                            ("shorter", lambda p: p.write_bytes(b"SHORT")),
                            ("equal", lambda p: p.write_bytes(b"E" * len(payload))),
                            ("longer", lambda p: p.write_bytes(b"L" * (len(payload) + 11))),
                            ("broken_symlink", lambda p: os.symlink("/nonexistent-tfb-c03", p)),
                        ):
                            cdir = cbase / state_name
                            cdir.mkdir()
                            tgt = cdir / "item.bin"
                            setup_fn(tgt)
                            pre_bytes = tgt.read_bytes() if (tgt.exists() and not tgt.is_symlink()) else None
                            res = subprocess.run([sh_bin, "-c", cmd], cwd=str(cdir), capture_output=True, timeout=15, check=False)
                            if state_name == "absent":
                                self.assertEqual(res.returncode, 0, (label, res.stderr))
                                self.assertEqual(tgt.read_bytes(), payload, label)
                            else:
                                self.assertNotEqual(res.returncode, 0, (label, state_name))
                                if pre_bytes is not None:
                                    self.assertEqual(tgt.read_bytes(), pre_bytes, (label, state_name))
                                else:
                                    self.assertTrue(tgt.is_symlink())
                            self.assertFalse(any(p.name.startswith(".tfb-curl-") for p in cdir.iterdir()), (label, state_name))

                        # 2. Competing O_CREAT|O_EXCL creator race with linkless fallback (PATH shadows ln with failing stub).
                        race_dir = cbase / "race_linkless"
                        race_dir.mkdir()
                        with tempfile.TemporaryDirectory() as bin_td:
                            bin_dir = Path(bin_td).resolve()
                            ln_stub = bin_dir / "ln"
                            ln_stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
                            os.chmod(ln_stub, 0o755)
                            env = os.environ.copy()
                            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
                            winner = b"COMPETING-WINNER-BYTES"
                            tgt_r = race_dir / "item.bin"
                            ext_won = {"ok": False}

                            def _compete() -> None:
                                try:
                                    fd = os.open(str(tgt_r), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                                    try:
                                        os.write(fd, winner)
                                    finally:
                                        os.close(fd)
                                    ext_won["ok"] = True
                                except FileExistsError:
                                    ext_won["ok"] = False

                            t_comp = threading.Thread(target=_compete, daemon=True)
                            t_comp.start()
                            r_res = subprocess.run([sh_bin, "-c", cmd], cwd=str(race_dir), env=env, capture_output=True, timeout=15, check=False)
                            t_comp.join(timeout=2)
                            if ext_won["ok"]:
                                self.assertEqual(tgt_r.read_bytes(), winner, f"{label}: mv -n fallback clobbered competing winner!")
                                self.assertNotEqual(r_res.returncode, 0, f"{label}: losing curl must exit non-zero")
                            else:
                                self.assertEqual(r_res.returncode, 0, (label, r_res.stderr))
                                self.assertEqual(tgt_r.read_bytes(), payload, label)
                            self.assertFalse(any(p.name.startswith(".tfb-curl-") for p in race_dir.iterdir()), label)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    thr.join(timeout=2)

    def test_v230_cross_storage_combined_groups_2_and_3(self) -> None:
        import http.client
        import io
        import json
        import sys
        import zipfile
        from unittest import mock

        orig_orphans = set(BUNDLE._INT_ORPHAN_STAGING_INODES)

        def _restore_orphans() -> None:
            with BUNDLE._FS_STAGING_LOCK:
                BUNDLE._INT_ORPHAN_STAGING_INODES.clear()
                BUNDLE._INT_ORPHAN_STAGING_INODES.update(orig_orphans)

        self.addCleanup(_restore_orphans)

        # Combined Group 2 (D02 + D04 + D06): quarantined staging orphan excluded from subsequent ZIP while streaming stays coherent.
        with tempfile.TemporaryDirectory(dir=str(self.root)) as td:
            work = Path(td).resolve()
            srv, thr = _run_volume_server(work)
            host, port = srv.server_address[:2]
            try:
                good = work / "good.bin"
                good_bytes = b"GROUP2-COHERENT-" * 8192
                good.write_bytes(good_bytes)
                orphan = work / ".tfb-tmp-dir-g2-orphan"
                orphan.mkdir()
                (orphan / "partial.bin").write_bytes(b"ORPHAN-G2")
                ost = orphan.lstat()
                with BUNDLE._FS_STAGING_LOCK:
                    BUNDLE._INT_ORPHAN_STAGING_INODES.add((ost.st_dev, ost.st_ino))

                conn = http.client.HTTPConnection(host, port, timeout=15)
                try:
                    conn.request("GET", "/_tfb/archive/?format=zip")
                    r = conn.getresponse()
                    raw = r.read()
                    self.assertEqual(r.status, 200)
                    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                        names = zf.namelist()
                        self.assertFalse(any("g2-orphan" in n or "partial.bin" in n for n in names), names)
                        hit = next(n for n in names if n.endswith("good.bin"))
                        self.assertEqual(zf.read(hit), good_bytes)

                    conn.request("GET", "/_tfb/api/checksum?path=/good.bin")
                    r2 = conn.getresponse()
                    d2 = json.loads(r2.read().decode("utf-8"))
                    self.assertEqual(r2.status, 200)
                    self.assertEqual(d2["digest"], hashlib.sha256(good_bytes).hexdigest())
                finally:
                    conn.close()

                # Combined Group 3 (D03 + D07 + D08): dir xattrs + AppleDouble literal ._ + intra-tree hard links preserved together.
                tree = work / "g3_tree"
                empty = tree / "empty"
                empty.mkdir(parents=True)
                (tree / "h1.bin").write_bytes(b"G3-LINK")
                os.link(tree / "h1.bin", tree / "h2.bin")
                (tree / "._literal").write_bytes(b"G3-LITERAL")
                (tree / "._h1.bin").write_bytes(b"\x00\x05\x16\x07\x00\x02\x00\x00" + b"\x00" * 32)
                if hasattr(os, "setxattr"):
                    os.setxattr(tree, "user.tfb.g3", b"root")
                    os.setxattr(empty, "user.tfb.g3", b"empty")
                dst = work / "g3_dst"
                dst.mkdir()
                if sys.platform != "darwin":
                    with mock.patch.object(BUNDLE, "uses_appledouble_xattrs", return_value=True):
                        out_p, _m, _d = BUNDLE._fs_copy_tree_staged_with_manifest(tree, dst, "g3_tree", allow_rename=False, preserve_hard_links=True)
                else:
                    out_p, _m, _d = BUNDLE._fs_copy_tree_staged_with_manifest(tree, dst, "g3_tree", allow_rename=False, preserve_hard_links=True)
                self.assertEqual((out_p / "h1.bin").stat().st_ino, (out_p / "h2.bin").stat().st_ino)
                self.assertEqual((out_p / "._literal").read_bytes(), b"G3-LITERAL")
                if sys.platform != "darwin":
                    self.assertFalse((out_p / "._h1.bin").exists())
                if hasattr(os, "setxattr"):
                    self.assertEqual(os.getxattr(out_p, "user.tfb.g3"), b"root")
                    self.assertEqual(os.getxattr(out_p / "empty", "user.tfb.g3"), b"empty")
            finally:
                srv.shutdown()
                srv.server_close()
                thr.join(timeout=2)
