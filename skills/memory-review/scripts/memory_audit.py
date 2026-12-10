#!/usr/bin/env python3
"""Механические проверки памяти Claude Code.

Скрипт не принимает решений по содержанию. Он находит то, что можно исправить
без пользователя, и собирает метрики для ревизии.

Команды:
  locate                      — найти каталоги памяти
  backup  [--dir D]           — сделать резервную копию каталога памяти
  audit   [--dir D] [--json]  — отчёт о проблемах
  fix     [--dir D] [--only K,K] — применить безопасные исправления
  stamp   [--dir D]           — записать дату ревизии в первую строку MEMORY.md

Безопасные исправления (fix):
  dangling   — убрать ссылки [[x]] на несуществующие заметки
  index      — убрать из MEMORY.md ссылки на несуществующие файлы,
               добавить заметки без записи в индекс в раздел «Без раздела»
  emptyrefs  — убрать хвосты «см. .» после удалённых ссылок
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import sys

INDEX = "MEMORY.md"
REVISION_RE = re.compile(r"^Последняя ревизия памяти: (\d{4}-\d{2}-\d{2})", re.M)
LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
INDEX_LINK_RE = re.compile(r"\]\(([^)\s]+\.md)\)")
EMPTY_REF_RE = re.compile(r"(?:[Сс]м\.|[Сс]вязано(?: с)?|скилл)\s*:?\s*\.(?=\s|$)")
# Признаки «живого» статуса, который устаревает молча. Общие слова —
# для любой работы, остальные — для работы с кодом.
STATUS_RE = re.compile(
    r"(в работе|ожида\w+ ответ|жд[её]т ответ|ждём|не отправ\w+|не подписан|"
    r"на согласовани|на проверке|не оплачен|не сдан|пока не|ещё не|"
    r"черновик|in progress|pending|waiting|not sent|draft|"
    r"не смерж|не запуш|не выкач|ждёт ревью|PR открыт|"
    r"локальн\w* ветк|ветк\w* локальн|not merged|not pushed)",
    re.I,
)
DATED_STATUS_RE = re.compile(r"Статус на \d{2}\.\d{2}\.\d{4}")
DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b|\b(\d{2})\.(\d{2})\.(20\d{2})\b")
CYR = re.compile(r"[а-яё]", re.I)
LAT = re.compile(r"[a-z]", re.I)


def default_dirs():
    return sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/memory")))


def pick_dir(arg):
    if arg:
        return os.path.abspath(os.path.expanduser(arg))
    dirs = [d for d in default_dirs() if os.path.isfile(os.path.join(d, INDEX))]
    if len(dirs) == 1:
        return dirs[0]
    sys.exit("Укажи --dir. Найдено каталогов памяти: %d\n%s" % (len(dirs), "\n".join(dirs)))


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


def parse_note(path):
    s = read(path)
    m = re.match(r"---\n(.*?)\n---\n?(.*)", s, re.S)
    if not m:
        return {"ok": False, "text": s, "body": s, "fm": ""}
    fm, body = m.group(1), m.group(2)
    name = re.search(r"^name:\s*(.+)$", fm, re.M)
    desc = re.search(r"^description:\s*(.+)$", fm, re.M)
    typ = re.search(r"^\s*type:\s*(\S+)", fm, re.M)
    return {
        "ok": bool(name and desc),
        "text": s,
        "fm": fm,
        "body": body,
        "name": name.group(1).strip().strip("\"'") if name else None,
        "description": desc.group(1).strip().strip("\"'") if desc else "",
        "type": typ.group(1) if typ else None,
    }


def lang_ratio(text):
    text = re.sub(r"`[^`]*`|```.*?```|\[\[[^\]]*\]\]|https?://\S+", " ", text, flags=re.S)
    c, l = len(CYR.findall(text)), len(LAT.findall(text))
    return c / (c + l) if c + l else 1.0


def latest_date(text):
    best = None
    for m in DATE_RE.finditer(text):
        try:
            if m.group(1):
                d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            else:
                d = dt.date(int(m.group(6)), int(m.group(5)), int(m.group(4)))
        except ValueError:
            continue
        if best is None or d > best:
            best = d
    return best


def load(d):
    notes = {}
    for p in sorted(glob.glob(os.path.join(d, "*.md"))):
        f = os.path.basename(p)
        if f == INDEX:
            continue
        n = parse_note(p)
        n["file"] = f
        n["size"] = os.path.getsize(p)
        notes[f] = n
    return notes


def known_names(notes):
    k = set()
    for f, n in notes.items():
        for v in (f[:-3], n.get("name")):
            if v:
                k |= {v, v.replace("-", "_"), v.replace("_", "-")}
    return k


def audit(d, claude_md=None):
    notes = load(d)
    idx_path = os.path.join(d, INDEX)
    idx = read(idx_path) if os.path.exists(idx_path) else ""
    idx_links = set(INDEX_LINK_RE.findall(idx))
    files = set(notes)
    known = known_names(notes)
    today = dt.date.today()
    r = {
        "dir": d,
        "notes": len(notes),
        "bytes": sum(n["size"] for n in notes.values()),
        "index_bytes": len(idx.encode("utf-8")),
        "revision_date": None,
        "auto": {"dangling": [], "index_missing_file": sorted(idx_links - files),
                 "index_unlisted": sorted(files - idx_links), "emptyrefs": []},
        "manual": {"bad_frontmatter": [], "english": [], "long_description": [],
                   "undated_status": [], "large": [], "old": [], "claude_md_dupes": []},
    }
    m = REVISION_RE.search(idx)
    if m:
        r["revision_date"] = m.group(1)
    for f, n in notes.items():
        if not n["ok"]:
            r["manual"]["bad_frontmatter"].append(f)
        for l in LINK_RE.findall(n["text"]):
            if l not in known:
                r["auto"]["dangling"].append([f, l])
        if EMPTY_REF_RE.search(n["body"]):
            r["auto"]["emptyrefs"].append(f)
        if lang_ratio(n["description"]) < 0.3 or lang_ratio(n["body"][:1500]) < 0.3:
            r["manual"]["english"].append(f)
        if len(n["description"]) > 160:
            r["manual"]["long_description"].append([f, len(n["description"])])
        for line in n["body"].splitlines():
            if STATUS_RE.search(line) and not DATED_STATUS_RE.search(line):
                r["manual"]["undated_status"].append([f, line.strip()[:160]])
                break
        if n["size"] > 4500:
            r["manual"]["large"].append([f, n["size"]])
        ld = latest_date(n["text"])
        if ld and (today - ld).days > 60:
            r["manual"]["old"].append([f, ld.isoformat()])
    r["manual"]["large"].sort(key=lambda x: -x[1])
    r["manual"]["old"].sort(key=lambda x: x[1])
    if claude_md and os.path.exists(claude_md):
        cm = read(claude_md).lower()
        for f, n in notes.items():
            words = [w for w in re.findall(r"[а-яёa-z_]{5,}", n["description"].lower())]
            if len(words) >= 4:
                hit = sum(1 for w in set(words) if w in cm) / len(set(words))
                if hit >= 0.8:
                    r["manual"]["claude_md_dupes"].append([f, round(hit, 2)])
    return r


def human(r):
    out = []
    out.append("Каталог: %s" % r["dir"])
    out.append("Заметок: %d, %.0f КБ; индекс %.1f КБ; последняя ревизия: %s" % (
        r["notes"], r["bytes"] / 1024, r["index_bytes"] / 1024, r["revision_date"] or "нет"))
    a, m = r["auto"], r["manual"]
    out.append("\n== Исправляется автоматически (fix) ==")
    out.append("битые ссылки [[...]]: %d" % len(a["dangling"]))
    out.append("в индексе ссылки на несуществующие файлы: %d" % len(a["index_missing_file"]))
    out.append("заметки без записи в индексе: %d" % len(a["index_unlisted"]))
    out.append("пустые хвосты «см. .»: %d" % len(a["emptyrefs"]))
    out.append("\n== Требует чтения или решения ==")
    for k, title in [("bad_frontmatter", "битый frontmatter"), ("english", "на английском"),
                     ("long_description", "описание длиннее 160 символов"),
                     ("undated_status", "статус без даты"), ("large", "больше 4,5 КБ"),
                     ("old", "свежая дата старше 60 дней"),
                     ("claude_md_dupes", "похоже на дубль CLAUDE.md")]:
        v = m[k]
        out.append("%s: %d" % (title, len(v)))
        for x in v[:15]:
            out.append("  - " + (" | ".join(map(str, x)) if isinstance(x, list) else x))
        if len(v) > 15:
            out.append("  … ещё %d" % (len(v) - 15))
    return "\n".join(out)


def fix(d, only):
    notes = load(d)
    known = known_names(notes)
    done = {"dangling": 0, "index": 0, "emptyrefs": 0}
    for f, n in notes.items():
        p = os.path.join(d, f)
        s = orig = n["text"]
        if "dangling" in only:
            def repl(m):
                if m.group(1) in known:
                    return m.group(0)
                done["dangling"] += 1
                return "\x00"
            s = LINK_RE.sub(repl, s)
            s = re.sub(r",\s*\x00|\x00\s*,\s*|\x00", "", s)
            s = re.sub(r"\(\s*(?:см\.?\s*)?\)", "", s)
        if "emptyrefs" in only:
            s2 = EMPTY_REF_RE.sub("", s)
            if s2 != s:
                done["emptyrefs"] += 1
                s = s2
        if s != orig:
            s = re.sub(r"[ \t]+(?=\n|$)", "", s)
            write(p, s)
    if "index" in only:
        ip = os.path.join(d, INDEX)
        idx = read(ip) if os.path.exists(ip) else ""
        files = set(notes)
        out = []
        for line in idx.splitlines(keepends=True):
            links = INDEX_LINK_RE.findall(line)
            dead = [l for l in links if l not in files]
            if dead and line.lstrip().startswith("- "):
                items = re.split(r";\s+(?=\[)", line.rstrip("\n")[line.index("- ") + 2:])
                keep = [it for it in items if not any("(%s)" % l in it for l in dead)]
                done["index"] += len(dead)
                if not keep:
                    continue
                line = "- " + "; ".join(keep) + "\n"
            out.append(line)
        idx = "".join(out)
        listed = set(INDEX_LINK_RE.findall(idx))
        missing = sorted(files - listed)
        if missing:
            if "## Без раздела" not in idx:
                idx = idx.rstrip("\n") + "\n\n## Без раздела\n"
            for f in missing:
                desc = notes[f]["description"][:90] or f[:-3]
                idx += "- [%s](%s)\n" % (desc, f)
                done["index"] += 1
        write(ip, idx)
    return done


def backup(d):
    stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    dst = "%s-backup-%s" % (d.rstrip("/"), stamp)
    shutil.copytree(d, dst)
    return dst


def stamp_revision(d):
    ip = os.path.join(d, INDEX)
    idx = read(ip) if os.path.exists(ip) else ""
    line = "Последняя ревизия памяти: %s." % dt.date.today().isoformat()
    if REVISION_RE.search(idx):
        idx = re.sub(r"^Последняя ревизия памяти: [^\n]*", line, idx, count=1, flags=re.M)
    else:
        idx = line + "\n\n" + idx
    write(ip, idx)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["locate", "backup", "audit", "fix", "stamp"])
    ap.add_argument("--dir")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--claude-md", default=os.path.expanduser("~/.claude/CLAUDE.md"))
    ap.add_argument("--only", default="dangling,index,emptyrefs")
    a = ap.parse_args()
    if a.cmd == "locate":
        for x in default_dirs():
            n = len(glob.glob(os.path.join(x, "*.md")))
            print("%s\t%d файлов%s" % (x, n, "" if os.path.exists(os.path.join(x, INDEX)) else "\t(нет MEMORY.md)"))
        return
    d = pick_dir(a.dir)
    if a.cmd == "backup":
        print(backup(d))
    elif a.cmd == "audit":
        r = audit(d, a.claude_md)
        print(json.dumps(r, ensure_ascii=False, indent=1) if a.json else human(r))
    elif a.cmd == "fix":
        print(json.dumps(fix(d, set(a.only.split(","))), ensure_ascii=False))
    elif a.cmd == "stamp":
        stamp_revision(d)
        print("ok")


if __name__ == "__main__":
    main()
