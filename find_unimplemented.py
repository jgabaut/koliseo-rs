#!/usr/bin/python3
"""
find_unimplemented.py — koliseo-rs parity checker.

Based on raylib-rs script.
See https://github.com/raylib-rs/raylib-rs.

Scans koliseo.h for every KLS_API function, classifies it as:
  [x]  implemented (ffi::<Name> found in raylib/src/core/)
  [~]  intentionally skipped (Rust std / listed below)
  [ ]  TODO — not yet wrapped

Usage:
    python find_unimplemented.py        # from repo root
"""

import os

# ---------------------------------------------------------------------------
# Functions intentionally not wrapped
# ---------------------------------------------------------------------------
wont_impl = {
    "kls__deduce_align" : "kls__ prefix",
    "kls__handle_push_result" : "kls__ prefix",
    "kls__advance" : "kls__ prefix",
    "kls__temp_advance" : "kls__ prefix",
    "kls__check_available_nogrow" : "kls__ prefix",
    "kls__check_available" : "kls__ prefix",
    "kls_formatSize" : "Internal helper",
    "kls_strdup" : "Marked as experimental",
    "kls_strdup_arr" : "Marked as experimental",
    "kls_t_strdup" : "Marked as experimental",
    "kls_t_strdup_arr" : "Marked as experimental",
}

def extract_func_name(line):
    """Parse a function name from an KLS_API declaration line."""
    try:
        tokens = line.split()
        # Find the token containing '('
        for tok in tokens:
            if "(" in tok:
                name = tok.split("(")[0].replace("*", "").strip()
                if name and not name.endswith("_dbg") and not name.endswith("_dbg__"):
                    return name
    except Exception:
        pass
    return None


def load_src_files(directory):
    """Read all .rs files under directory (recursive) into a list of strings.

    Uses os.walk so that files in subdirectories (e.g. core/callbacks/) are
    included, preventing subdir-only wrappers from being falsely marked TODO.
    """
    src_files = []
    try:
        for dirpath, _dirnames, filenames in os.walk(directory):
            for filename in filenames:
                if not filename.endswith(".rs"):
                    continue
                filepath = os.path.join(dirpath, filename)
                try:
                    with open(filepath, encoding="utf-8", errors="replace") as f:
                        src_files.append(f.read())
                except OSError:
                    pass
    except OSError:
        pass
    return src_files


def classify(func_name, src_files):
    """Return ("x"|"~"|" ", reason_or_None)."""
    if func_name in wont_impl:
        return ("~", wont_impl[func_name])
    for content in src_files:
        if "koliseo_sys::" + func_name in content:
            return ("x", None)
    return (" ", None)


# ---------------------------------------------------------------------------
# Section-header detection
# A line is treated as a section header when it is a // comment that:
#   - is not a NOTE/WARNING continuation, and
#   - contains 'function' or 'module' (case-insensitive), and
#   - at least one KLS_API appears in the next 30 lines.
# ---------------------------------------------------------------------------
def is_section_header(line, lookahead_lines, opener):
    stripped = line.strip()
    if not stripped.startswith("//"):
        return False
    text = stripped[2:].strip()
    if not text:
        return False
    tl = text.lower()
    # Must look like a standalone header, not a NOTE/WARNING prefix
    if tl.startswith("note:") or tl.startswith("warning"):
        return False
    if "function" not in tl and "module" not in tl:
        return False
    # Confirm at least one API line follows (match exact opener prefix)
    return any(l.startswith(opener) for l in lookahead_lines)


def parse_header(h_path, opener):
    """
    Parse h_path for API lines grouped under section headers.

    opener is the exact prefix for API lines, e.g. "KLS_API"
    Section-header detection uses "KLS_API" or the trimmed opener in the lookahead.

    Returns:
        sections: list of (section_name, [func_name, ...]) in order
    """
    with open(h_path, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    # For lookahead/section detection we always match on the exact opener.
    sections = []
    current_section = "General"
    current_funcs = []

    for i, line in enumerate(lines):
        lookahead = lines[i : i + 30]
        if is_section_header(line, lookahead, opener):
            # Flush previous section
            if current_funcs:
                sections.append((current_section, current_funcs))
                current_funcs = []
            current_section = line.strip()[2:].strip()
        elif line.startswith(opener):
            # It's an API declaration
            name = extract_func_name(line)
            if name:
                current_funcs.append(name)

    # Flush last section
    if current_funcs:
        sections.append((current_section, current_funcs))

    return sections


# ---------------------------------------------------------------------------
# Build parity table for one header
# ---------------------------------------------------------------------------
def build_parity(sections, src_files):
    """
    Returns:
        rows: list of (section, func_name, status, reason)
        counts: dict with n_impl, n_skip, n_todo, n_total
    """
    rows = []
    n_impl = n_skip = n_todo = 0
    for section, funcs in sections:
        for fn in funcs:
            status, reason = classify(fn, src_files)
            rows.append((section, fn, status, reason))
            if status == "x":
                n_impl += 1
            elif status == "~":
                n_skip += 1
            else:
                n_todo += 1
    n_total = n_impl + n_skip + n_todo
    return rows, {"n_impl": n_impl, "n_skip": n_skip, "n_todo": n_todo, "n_total": n_total}


# ---------------------------------------------------------------------------
# Emit checklist section to an open file handle
# ---------------------------------------------------------------------------
def write_section_rows(out, rows):
    """Write grouped rows (must all be the same section within a caller loop)."""
    current_section = None
    for (section, fn, status, reason) in rows:
        if section != current_section:
            out.write(f"\n### {section}\n\n")
            current_section = section
        if status == "~":
            # NOTE: [~] is a visual convention meaning "intentionally skipped".
            # It is NOT standard GitHub task-list syntax (GitHub only renders
            # [x] and [ ] as checkboxes).  The legend in the generated file
            # explains this to human readers; this comment is for maintainers.
            out.write(f"- [~] `{fn}` — {reason}\n")
        elif status == "x":
            out.write(f"- [x] `{fn}`\n")
        else:
            out.write(f"- [ ] `{fn}`\n")


# ---------------------------------------------------------------------------
# Console summary (keeps original behaviour)
# ---------------------------------------------------------------------------
def print_todo(lib_name, rows):
    print(f"===== {lib_name} (TODO) =====")
    for (_, fn, status, _) in rows:
        if status == " ":
            print(f"- [ ] {fn}")
    print()

from pathlib import Path

def update_readme(curr, tot, wont_impl, todo):
    width = 20

    if tot == 0:
        bar = "░" * width
        pct = 0
    else:
        completed = round(width * curr / tot)
        wont = round(width * wont_impl / tot)
        in_progress = round(width * todo / tot)
        pending = max(0, width - completed - wont - in_progress)

        bar = (
            "█" * completed +
            "▓" * wont +
            "▒" * in_progress +
            "░" * pending
        )
    counted = curr + wont_impl if tot else 0
    pct = counted / tot * 100 if tot else 0

    new_line = (
        f"Progress: [{bar}] {pct:.1f}% "
        f"({counted}/{tot} completed [{wont_impl} wontimpl])"
    )

    path = Path("README.md")
    content = path.read_text(encoding="utf-8")

    start = "<!-- PROGRESS_START -->"
    end = "<!-- PROGRESS_END -->"

    before, rest = content.split(start, 1)
    _, after = rest.split(end, 1)

    path.write_text(
        before + start + "\n" + new_line + "\n" + end + after,
        encoding="utf-8"
    )

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
KLS_H = "./koliseo-sys/koliseo/src/koliseo.h"
CORE_DIR = "./koliseo/src/"
OUT_PATH = "./parity_checklist.md"

koliseo_src = load_src_files(CORE_DIR)
koliseo_sections = parse_header(KLS_H, "KLS_API")
koliseo_rows, koliseo_counts = build_parity(koliseo_sections, koliseo_src)

# --- Console output ---
print_todo("koliseo", koliseo_rows)

kc = koliseo_counts
print(
    f"koliseo  : {kc['n_impl']:3d} implemented · {kc['n_skip']:3d} wont-impl · "
    f"{kc['n_todo']:3d} TODO of {kc['n_total']} KLS_API fns"
)

# --- Write checklist ---
os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
with open(OUT_PATH, "w", encoding="utf-8") as out:
    # --- raylib section ---
    out.write("# koliseo 0.8 ↔ safe-binding parity checklist\n\n")
    out.write(
        f"_Generated by `find_unimplemented.py`. "
        f"{kc['n_impl']} implemented · "
        f"{kc['n_skip']} wont-impl (std/shim) · "
        f"{kc['n_todo']} TODO of {kc['n_total']} KLS_API fns._\n\n"
    )
    out.write(
        "Legend: `[x]` wrapped · `[~]` intentionally skipped (Rust std / see reason) · `[ ]` TODO\n\n"
    )
    out.write("## koliseo.h — KLS_API surface\n")
    write_section_rows(out, koliseo_rows)

print(f"\nChecklist written -> {OUT_PATH}")
update_readme(kc['n_impl'], kc['n_total'], kc['n_skip'], kc['n_todo'])
print(f"\nUpdated README")
