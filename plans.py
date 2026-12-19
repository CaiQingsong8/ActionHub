"""ActionHub Markdown project and checklist parsing."""
import pathlib
import re

PLAN_PRIORITIES = ("P0", "P1", "P2", "P3", "P4")

def parse_list_value(raw: str):
    raw = raw.strip()
    if not raw or raw == "[]":
        return []
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip().strip('"').strip("'")]
    return [x.strip().strip('"').strip("'") for x in raw.split(",") if x.strip()]

def parse_frontmatter(text: str):
    """Lightweight YAML frontmatter parser (stdlib only)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text, 0
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return {}, text, 0

    meta = {}
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        k, v = stripped.split(":", 1)
        key = k.strip()
        val = v.strip()
        # Strip inline comment if not inside URL
        if " #" in val and "://" not in val:
            val = val.split(" #", 1)[0].strip()
        if key in ("depends_on", "relates_to", "tags"):
            meta[key] = parse_list_value(val)
        else:
            meta[key] = val.strip('"').strip("'")

    body = "\n".join(lines[end_idx + 1 :])
    return meta, body, end_idx + 1

def estimate_task_minutes(text: str) -> int:
    """Fallback duration estimate (30m..120m) when a checklist line has no explicit duration tag."""
    low = (text or "").lower()
    if any(k in low for k in ("报告", "深度", "改造", "迁移", "实验", "v2", "复盘", "调研")):
        return 90
    if any(k in low for k in ("划定", "新建", "env", "环境变量", "习惯", "核查")):
        return 30
    return 60

def parse_task_duration_and_clean(raw_text: str) -> tuple:
    text_no_date = re.sub(r"\s*@\d{4}-\d{2}-\d{2}\b", "", raw_text).strip()
    dur_re = re.compile(r"\s*[（(]\s*约?\s*(\d+(?:\.\d+)?)\s*(h|小时|m|分钟)\s*[）)]", re.I)
    m = dur_re.search(text_no_date)
    est_minutes = None
    if m:
        val = float(m.group(1))
        unit = m.group(2).lower()
        mins = val * 60.0 if unit in ("h", "小时") else val
        est_minutes = max(30, min(480, round(mins)))
        text_no_date = dur_re.sub("", text_no_date).strip()
    if est_minutes is None:
        est_minutes = estimate_task_minutes(text_no_date)
    return text_no_date, est_minutes

def task_study_material(lines, start):
    """Read only consecutive indented annotations belonging to this checkbox."""
    material = {}
    for i in range(start, len(lines)):
        annotation = re.match(r"^\s+>\s*(练习提示|资料|快问|考点)：(.+)$", lines[i])
        if not annotation:
            break
        kind, content = annotation.groups()
        if kind == "练习提示":
            material["study_tip"] = content.strip()
        elif kind == "考点":
            topic, _, tools = content.partition("｜")
            if topic.strip():
                material["study_topic"] = topic.strip()
                material["study_tools"] = tools.strip()
        elif kind == "快问":
            parts = [s.strip() for s in content.split("｜")]
            if len(parts) == 5 and all(parts) and parts[3] in ("A", "B"):
                question, a, b, key, reason = parts
                material["quiz"] = {"question": question, "options": [a, b],
                                    "answer": "AB".index(key), "reason": reason}
        else:
            for label, url in re.findall(r"\[([^\]]+)\]\((https://[^\s()]+)\)", content):
                material.setdefault("resources", []).append({"label": label, "url": url})
    return material

def parse_markdown_plan(file_path: pathlib.Path, source_kind: str = "plans"):
    text = file_path.read_text(encoding="utf-8")
    meta, body, body_start_line = parse_frontmatter(text)
    all_lines = text.splitlines()

    # Fallback title from first H1 or filename
    title = meta.get("title")
    if not title:
        for ln in body.splitlines():
            m = re.match(r"^#\s+(.+)$", ln.strip())
            if m:
                title = m.group(1).strip()
                break
    if not title:
        title = file_path.stem

    plan_id = meta.get("id") or re.sub(r"[^a-zA-Z0-9_-]+", "-", file_path.stem).strip("-").lower() or file_path.stem
    priority = str(meta.get("priority", "P2")).upper()
    if priority not in PLAN_PRIORITIES:
        priority = "P2"
    status = str(meta.get("status", "active")).lower()
    if source_kind == "archive" and status in ("", "active"):
        status = "archived"
    if status not in ("active", "blocked", "done", "paused", "closed", "archived"):
        status = "active"
    if status == "closed":
        status = "archived"  # 关闭已废除：统一归入归档

    # Extract checklist tasks with exact 0-based line numbers + optional @YYYY-MM-DD schedule tag
    tasks = []
    current_section = ""
    for idx in range(body_start_line, len(all_lines)):
        line = all_lines[idx]
        sec_m = re.match(r"^#{2,4}\s+(.+)$", line.strip())
        if sec_m:
            current_section = sec_m.group(1).strip()
            continue
        cb_m = re.match(r"^(\s*[-*]\s+)\[([ xX])\]\s+(.+)$", line)
        if cb_m:
            raw_text = cb_m.group(3).strip()
            sched_m = re.search(r"(?:^|\s)@(\d{4}-\d{2}-\d{2})\b", raw_text)
            sched_date = sched_m.group(1) if sched_m else ""
            clean_text, est_minutes = parse_task_duration_and_clean(raw_text)
            tasks.append({
                "line": idx,
                "source_line": line,
                "done": cb_m.group(2).lower() == "x",
                "text": clean_text,
                "scheduled_date": sched_date,
                "est_minutes": est_minutes,
                "section": current_section,
                **task_study_material(all_lines, idx + 1),
            })

    total_tasks = len(tasks)
    done_tasks = sum(1 for t in tasks if t["done"])
    if status == "done" and total_tasks == 0:
        progress = 100
    elif total_tasks > 0:
        progress = round((done_tasks / total_tasks) * 100)
    else:
        progress = 0

    summary = meta.get("summary", "")
    if not summary:
        for ln in body.splitlines():
            s = ln.strip()
            if s and not s.startswith("#") and not s.startswith(">") and not s.startswith("-") and not s.startswith("|"):
                summary = s[:120]
                break


    plan_obj = {
        "id": plan_id,
        "title": title,
        "priority": priority,
        "category": meta.get("category", "成长"),
        "status": status,
        "summary": summary,
        "due": meta.get("due", ""),
        "depends_on": meta.get("depends_on", []),
        "relates_to": meta.get("relates_to", []),
        "tags": meta.get("tags", []),
        "tasks": tasks,
        "total_tasks": total_tasks,
        "done_tasks": done_tasks,
        "progress": progress,
        "raw_markdown": body.strip(),
    }
    return plan_obj
