#!/usr/bin/env python
"""Compile locale/*/LC_MESSAGES/django.po to .mo without GNU gettext.

Usage: python tools/compile_messages.py
Equivalent to `django-admin compilemessages` for our simple catalogues
(no plural forms yet). Needed where msgfmt is unavailable.
"""

import ast
import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def parse_po(path):
    messages = {}
    msgid = msgstr = None
    state = None

    def flush():
        if msgid is not None:
            messages[msgid] = msgstr or ""

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("msgid "):
            flush()
            msgid = ast.literal_eval(line[6:].strip())
            msgstr = None
            state = "id"
        elif line.startswith("msgstr "):
            msgstr = ast.literal_eval(line[7:].strip())
            state = "str"
        elif line.startswith('"'):
            value = ast.literal_eval(line)
            if state == "id":
                msgid += value
            elif state == "str":
                msgstr = (msgstr or "") + value
    flush()
    return messages


def write_mo(messages, path):
    # Include the header entry (msgid "") so charset metadata is present.
    keys = sorted(messages)
    ids = b""
    strs = b""
    offsets = []
    for key in keys:
        id_bytes = key.encode("utf-8")
        str_bytes = messages[key].encode("utf-8")
        offsets.append((len(ids), len(id_bytes), len(strs), len(str_bytes)))
        ids += id_bytes + b"\x00"
        strs += str_bytes + b"\x00"
    header_size = 7 * 4
    table_size = len(keys) * 8
    id_table_offset = header_size
    str_table_offset = id_table_offset + table_size
    data_offset = str_table_offset + table_size
    out = [struct.pack(
        "Iiiiiii", 0x950412DE, 0, len(keys),
        id_table_offset, str_table_offset, 0, 0,
    )]
    for id_off, id_len, _s_off, _s_len in offsets:
        out.append(struct.pack("ii", id_len, data_offset + id_off))
    for _i_off, _i_len, str_off, str_len in offsets:
        out.append(struct.pack(
            "ii", str_len, data_offset + len(ids) + str_off
        ))
    out.append(ids)
    out.append(strs)
    path.write_bytes(b"".join(out))
    return len(keys)


def main():
    po_files = sorted(ROOT.glob("locale/*/LC_MESSAGES/django.po"))
    if not po_files:
        print("No .po files found", file=sys.stderr)
        return 1
    for po in po_files:
        messages = parse_po(po)
        mo = po.with_suffix(".mo")
        count = write_mo(messages, mo)
        print(f"{po.relative_to(ROOT)} -> {mo.name} ({count} messages)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
