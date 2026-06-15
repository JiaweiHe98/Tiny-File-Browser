# Tiny File Browser

Tiny File Browser is a single-file Python web file manager that uses only the
standard library. It is designed for SSH sessions where you want to copy, paste,
or stream one script and immediately browse files from a browser.

## Features

- Browse folders and download files
- Upload multiple files or folders with progress and speed
- Rename files and directories
- Delete files and directory trees
- Live-refresh open browser tabs with WebSockets
- Bind to a specific IP/NIC with `--bind`
- No package installation required

## Run Without Saving The Script

Downloads the Python script from GitHub and runs it immediately, serving the current folder on 127.0.0.1:8000 without saving a file.

```bash
curl -fsSL https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/test_file_browser.py | python3 - --root "$PWD" --bind 127.0.0.1 --port 8000
```

Open:

```text
http://127.0.0.1:8000/
```

## Deploy On A Remote SSH Host

For local-only access through an SSH tunnel, run this on the remote host:

```bash
curl -fsSL https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/test_file_browser.py | python3 - --root "$PWD" --bind 127.0.0.1 --port 8000
```

Then run this on your local computer:

```bash
ssh -L 8000:127.0.0.1:8000 user@server
```

Open `http://127.0.0.1:8000/` locally.

## Bind To A Network Interface

Expose it on all IPv4 interfaces:

```bash
curl -fsSL https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/test_file_browser.py | python3 - --root "$PWD" --bind 0.0.0.0 --port 8000
```

Or bind to one specific IP/NIC:

```bash
curl -fsSL https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/test_file_browser.py | python3 - --root "$PWD" --bind 192.168.1.25 --port 8000
```

Only expose the server on trusted networks. The app can upload, rename, and
delete files inside the selected root.

## Local File Run

If you already saved `file_browser.py`:

```bash
python3 file_browser.py --root . --bind 127.0.0.1 --port 8000
```

## Tests

```bash
python3 -m unittest test_file_browser.py
```
