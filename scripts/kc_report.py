#!/usr/bin/env python3
"""Отчёт по контакт-центру: работа операторов, качество, эффективность.

Запуск:  python3 scripts/kc_report.py [папка_с_данными] [папка_отчётов]
По умолчанию читает data/, пишет в reports/.

Звонки: любой CSV/XLSX в data/ с колонками operator + (talk_sec или wait_sec).
Смены:  CSV/XLSX с колонкой scheduled_min или logged_min.
Файлы, в имени которых есть "template", пропускаются.
Метрика, для которой нет колонки, не считается — скрипт пишет, чего не хватает.
"""
import sys
from datetime import date
from pathlib import Path

import pandas as pd

SL_SEC = 20       # Service Level 80/20: ответ за 20 секунд
SL_TARGET = 0.80

# Возможные названия колонок в выгрузках (рус/англ) -> внутреннее имя
ALIASES = {
    "date": ["date", "дата", "day"],
    "operator": ["operator", "оператор", "agent", "агент", "фио", "сотрудник"],
    "call_id": ["call_id", "id", "id звонка", "номер звонка"],
    "answered": ["answered", "отвечен", "принят"],
    "wait_sec": ["wait_sec", "ожидание", "ожидание_сек", "queue_time", "asa"],
    "talk_sec": ["talk_sec", "разговор", "разговор_сек", "talk_time"],
    "hold_sec": ["hold_sec", "удержание", "hold", "hold_time"],
    "acw_sec": ["acw_sec", "постобработка", "acw", "wrap_up"],
    "fcr": ["fcr", "решено с первого раза", "first_call_resolution"],
    "csat": ["csat", "оценка клиента", "удовлетворенность"],
    "qa_score": ["qa_score", "qa", "оценка qa", "оценка качества", "чек-лист"],
    "complaint": ["complaint", "жалоба", "жалобы"],
    "scheduled_min": ["scheduled_min", "по графику", "график_мин", "план_мин"],
    "logged_min": ["logged_min", "в системе", "в_системе_мин", "login_min"],
    "break_min": ["break_min", "перерыв", "перерывы_мин"],
    "break_plan_min": ["break_plan_min", "перерыв_план", "норма перерыва"],
    "plan_calls": ["plan_calls", "план звонков", "план"],
}


def normalize(df):
    lookup = {a.lower(): k for k, al in ALIASES.items() for a in al}
    return df.rename(columns={c: lookup.get(str(c).strip().lower(), c) for c in df.columns})


def load(folder):
    calls, shifts, skipped = [], [], []
    for f in sorted(Path(folder).iterdir()):
        if f.name.startswith(".") or "template" in f.name.lower():
            continue
        if f.suffix.lower() == ".csv":
            df = pd.read_csv(f)
        elif f.suffix.lower() in (".xlsx", ".xls"):
            df = pd.read_excel(f)
        else:
            continue
        df = normalize(df)
        if "operator" not in df.columns:
            skipped.append(f"{f.name}: нет колонки operator/оператор")
        elif {"scheduled_min", "logged_min"} & set(df.columns):
            shifts.append(df)
        elif {"talk_sec", "wait_sec", "answered"} & set(df.columns):
            calls.append(df)
        else:
            skipped.append(f"{f.name}: не похоже ни на звонки, ни на смены")
    c = pd.concat(calls, ignore_index=True) if calls else None
    s = pd.concat(shifts, ignore_index=True) if shifts else None
    return c, s, skipped


def pct(x):
    return round(100 * x, 1) if pd.notna(x) else None


def build(calls, shifts):
    missing, center = [], {}
    ops = pd.DataFrame()

    if calls is not None:
        c = calls.copy()
        for col in ["wait_sec", "talk_sec", "hold_sec", "acw_sec", "fcr", "csat",
                    "qa_score", "complaint", "answered"]:
            if col in c.columns:
                c[col] = pd.to_numeric(c[col], errors="coerce")
        if "answered" not in c.columns:
            c["answered"] = 1
            missing.append("answered — все звонки считаются отвеченными, SL и пропущенные не точны")
        ans = c[c["answered"] == 1]

        center["Поступило звонков"] = len(c)
        center["Отвечено"] = len(ans)
        center["Пропущено, %"] = pct(1 - len(ans) / len(c)) if len(c) else None

        if "wait_sec" in c.columns:
            sl = ((c["answered"] == 1) & (c["wait_sec"] <= SL_SEC)).sum() / len(c)
            center[f"SL {int(SL_TARGET*100)}/{SL_SEC}, %"] = pct(sl)
            center["ASA, сек"] = round(ans["wait_sec"].mean(), 1)
        else:
            missing.append("wait_sec — нельзя посчитать SL 80/20 и ASA")

        g = ans.groupby("operator")
        ops["Звонков"] = g.size()
        if "talk_sec" in c.columns:
            handle = ans["talk_sec"].fillna(0)
            if "hold_sec" in ans.columns:
                handle = handle + ans["hold_sec"].fillna(0)
            if "acw_sec" in ans.columns:
                handle = handle + ans["acw_sec"].fillna(0)
            else:
                missing.append("acw_sec — AHT без постобработки")
            ans = ans.assign(handle_sec=handle)
            g = ans.groupby("operator")
            ops["AHT, сек"] = g["handle_sec"].mean().round(0)
            ops["Время обработки, мин"] = (g["handle_sec"].sum() / 60).round(1)
            center["AHT, сек"] = round(ans["handle_sec"].mean(), 0)
        else:
            missing.append("talk_sec — нельзя посчитать AHT и occupancy")
        if "hold_sec" in ans.columns:
            ops["Удержание, сек"] = g["hold_sec"].mean().round(0)
        if "acw_sec" in ans.columns:
            ops["ACW, сек"] = g["acw_sec"].mean().round(0)
        for col, name, kind in [("fcr", "FCR, %", "pct"), ("csat", "CSAT", "avg"),
                                ("qa_score", "QA, балл", "avg")]:
            if col in ans.columns:
                v = g[col].mean()
                ops[name] = (v * 100).round(1) if kind == "pct" else v.round(2)
                cv = ans[col].mean()
                center[name] = pct(cv) if kind == "pct" else round(cv, 2)
            else:
                missing.append(f"{col} — нет метрики {name}")
        if "complaint" in c.columns:
            ops["Жалобы"] = c.groupby("operator")["complaint"].sum()
            center["Жалобы"] = int(c["complaint"].sum())
        else:
            missing.append("complaint — нет учёта жалоб")
    else:
        missing.append("нет файла со звонками — нет AHT, SL, качества")

    if shifts is not None:
        s = shifts.copy()
        for col in ["scheduled_min", "logged_min", "break_min", "break_plan_min", "plan_calls"]:
            if col in s.columns:
                s[col] = pd.to_numeric(s[col], errors="coerce")
        gs = s.groupby("operator")
        if {"scheduled_min", "logged_min"} <= set(s.columns):
            ops["Соблюдение графика, %"] = (gs["logged_min"].sum() / gs["scheduled_min"].sum() * 100).round(1)
        else:
            missing.append("scheduled_min и logged_min — нет соблюдения графика (adherence)")
        if "break_min" in s.columns:
            ops["Перерывы, мин"] = gs["break_min"].sum()
            if "break_plan_min" in s.columns:
                ops["Перерасход перерывов, мин"] = (gs["break_min"].sum() - gs["break_plan_min"].sum()).clip(lower=0)
        if "logged_min" in s.columns and "Время обработки, мин" in ops.columns:
            avail = gs["logged_min"].sum() - (gs["break_min"].sum() if "break_min" in s.columns else 0)
            ops["Occupancy, %"] = (ops["Время обработки, мин"] / avail * 100).round(1)
            center["Occupancy, %"] = pct(ops["Время обработки, мин"].sum() / avail.sum())
        if "plan_calls" in s.columns and "Звонков" in ops.columns:
            ops["План звонков"] = gs["plan_calls"].sum()
            ops["План/факт, %"] = (ops["Звонков"] / ops["План звонков"] * 100).round(1)
    else:
        missing.append("нет файла смен — нет adherence, перерывов, occupancy, план/факт")

    if not ops.empty:
        ops["Рейтинг"] = score(ops)
        ops = ops.sort_values("Рейтинг", ascending=False)
        ops.insert(0, "Место", range(1, len(ops) + 1))
    return ops, center, missing


def score(ops):
    """Сводный балл 0–100: качество 40%, эффективность 40%, дисциплина 20%.
    Каждая метрика переводится в ранг-перцентиль среди операторов."""
    parts = {
        "QA, балл": (0.20, True), "CSAT": (0.10, True), "FCR, %": (0.10, True),
        "AHT, сек": (0.15, False), "План/факт, %": (0.15, True), "Occupancy, %": (0.10, True),
        "Соблюдение графика, %": (0.15, True), "Жалобы": (0.05, False),
    }
    total, wsum = 0, 0
    for col, (w, higher) in parts.items():
        if col in ops.columns and ops[col].notna().any():
            r = ops[col].rank(pct=True, ascending=higher).fillna(0.5)
            total = total + r * w
            wsum += w
    return (total / wsum * 100).round(0) if wsum else None


def findings(ops, center):
    out = []
    sl = next((v for k, v in center.items() if k.startswith("SL")), None)
    if sl is not None and sl < SL_TARGET * 100:
        out.append(f"SL {sl}% ниже цели {int(SL_TARGET*100)}%: не хватает людей на линии или растёт AHT.")
    if ops.empty:
        return out
    med = ops.median(numeric_only=True)
    for op, r in ops.iterrows():
        notes = []
        if "AHT, сек" in r and pd.notna(r["AHT, сек"]) and r["AHT, сек"] > med["AHT, сек"] * 1.25:
            notes.append(f"AHT {int(r['AHT, сек'])} с (медиана {int(med['AHT, сек'])}): прослушать длинные звонки, проверить знание скриптов")
        if "ACW, сек" in r and pd.notna(r["ACW, сек"]) and r["ACW, сек"] > med["ACW, сек"] * 1.5:
            notes.append(f"постобработка {int(r['ACW, сек'])} с: обучить быстрой фиксации в CRM")
        if "QA, балл" in r and pd.notna(r["QA, балл"]) and r["QA, балл"] < 80:
            notes.append(f"QA {r['QA, балл']}: разбор звонков с наставником")
        if "CSAT" in r and pd.notna(r["CSAT"]) and r["CSAT"] < 4:
            notes.append(f"CSAT {r['CSAT']}")
        if "FCR, %" in r and pd.notna(r["FCR, %"]) and r["FCR, %"] < 70:
            notes.append(f"FCR {r['FCR, %']}%: клиенты перезванивают")
        if "Жалобы" in r and r.get("Жалобы", 0) > 0:
            notes.append(f"жалоб: {int(r['Жалобы'])}")
        if "Соблюдение графика, %" in r and pd.notna(r["Соблюдение графика, %"]) and r["Соблюдение графика, %"] < 95:
            notes.append(f"соблюдение графика {r['Соблюдение графика, %']}%")
        if "Перерасход перерывов, мин" in r and r.get("Перерасход перерывов, мин", 0) > 0:
            notes.append(f"перерывы сверх нормы на {int(r['Перерасход перерывов, мин'])} мин")
        if "План/факт, %" in r and pd.notna(r["План/факт, %"]) and r["План/факт, %"] < 90:
            notes.append(f"план выполнен на {r['План/факт, %']}%")
        if notes:
            out.append(f"{op}: " + "; ".join(notes) + ".")
    return out


def main():
    data = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
    rep = Path(sys.argv[2] if len(sys.argv) > 2 else "reports")
    rep.mkdir(exist_ok=True)
    calls, shifts, skipped = load(data)
    if calls is None and shifts is None:
        print("В папке data/ нет выгрузок (файлы *template* не считаются).")
        for s in skipped:
            print(" -", s)
        sys.exit(1)
    ops, center, missing = build(calls, shifts)
    notes = findings(ops, center)
    stamp = date.today().strftime("%Y-%m-%d")
    xlsx = rep / f"kc_report_{stamp}.xlsx"
    with pd.ExcelWriter(xlsx) as w:
        pd.DataFrame(list(center.items()), columns=["Показатель", "Значение"]).to_excel(w, sheet_name="КЦ итого", index=False)
        ops.to_excel(w, sheet_name="Операторы")
        pd.DataFrame({"Вывод": notes or ["Явных проседаний нет."]}).to_excel(w, sheet_name="Выводы", index=False)
        pd.DataFrame({"Не хватает данных": missing + skipped or ["—"]}).to_excel(w, sheet_name="Данные", index=False)

    md = [f"# Отчёт КЦ, {stamp}", "", "## Итого по КЦ"]
    md += [f"- {k}: {v}" for k, v in center.items()]
    if not ops.empty:
        md += ["", "## Рейтинг (топ и низ)"]
        for op, r in ops.head(3).iterrows():
            md.append(f"- {int(r['Место'])}. {op}: {r['Рейтинг']}")
        if len(ops) > 3:
            md.append("- …")
            for op, r in ops.tail(3).iterrows():
                md.append(f"- {int(r['Место'])}. {op}: {r['Рейтинг']}")
    md += ["", "## Кто проседает и что делать"] + [f"- {n}" for n in (notes or ["Явных проседаний нет."])]
    if missing or skipped:
        md += ["", "## Не хватает данных"] + [f"- {m}" for m in missing + skipped]
    (rep / f"kc_report_{stamp}.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    print(f"\nФайлы: {xlsx} и {xlsx.with_suffix('.md')}")


if __name__ == "__main__":
    main()
