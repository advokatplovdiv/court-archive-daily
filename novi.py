# -*- coding: utf-8 -*-
"""НОВИ АКТОВЕ - ежедневно обхождане на всички съдилища (21.12.2026, направено на чисто).

Едно обхождане = всеки източник, последните NOVI_DAYS (14) дни по дата на акта; свалят се само липсващите актове.
  - всички съдилища с ЕПЕП от courts.json (районни, окръжни, административни, апелативни, СГС, СРС);
  - ВКС (само на лаптопа - vks.bg отказва на GitHub), ВАС, СЕС (само в GitHub).
Следващото обхождане е 24 ч след края на предишното. Прекъснато обхождане продължава от източника, на който е спряло.

Режими (NOVI_MODE):
  laptop - работи постоянно на заден план (пуска го задачата в Windows при включване и на всеки час);
           на всеки 5 дни, или веднага при проблем, отваря ОТЧЕТ.html в браузъра.
  github - вика се от пазача (keeper.yml); записва в хранилището; имейл на 10 дни и при проблем.

Тревога (истинска): източник без успешно обхождане повече от 48 ч (два поредни дни),
или цялото обхождане не е приключвало повече от 48 ч. Единичен неуспех не е тревога.

state/novi.json - ход на обхождането и покритие по източник; ОТЧЕТ.html - отчетът.
"""
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
MODE = os.environ.get("NOVI_MODE", "laptop")
DAYS = int(os.environ.get("NOVI_DAYS", "14"))
EVERY_H = 24                     # следващо обхождане - 24 ч след края на предишното
ALARM_H = 48                     # тревога: без успешно обхождане повече от толкова часа
REPORT_DAYS = 10 if MODE == "github" else 5
STATE = ROOT / "state"
STATE_F = STATE / "novi.json"
LOG_F = ROOT / "log.txt"
REPORT_F = ROOT / "ОТЧЕТ.html"
DEADLINE = float(os.environ.get("NOVI_DEADLINE", "0")) or None   # github: unix време, до което да работи
VKS_DIR = Path(os.environ.get("VKS_DIR", ROOT.parent / "vks"))   # лаптоп: папката на ВКС (supreme.py)
NAMES_F = ROOT / "names.json"


def now():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc) if s else None


def local(t):
    """Софийско време за отчета (без tzdata: зима +2, лято +3 - приблизително по месеца)."""
    off = 3 if 4 <= t.month <= 10 else 2
    return (t + dt.timedelta(hours=off)).strftime("%d.%m.%Y %H:%M")


def log(*a):
    line = " ".join(str(x) for x in a)
    print(line, flush=True)
    try:
        with open(LOG_F, "a", encoding="utf-8") as f:
            f.write(dt.datetime.now().strftime("%Y-%m-%d %H:%M ") + line + "\n")
    except OSError:
        pass


# ---------------- ЕПЕП (scrape.py) ----------------
import scrape as E  # noqa: E402

E.DATA = ROOT / "data"
E.STATE = STATE
E.MAX_MINUTES = 10 ** 9
E.T0 = time.time()
E.COMMIT_EVERY = 10 ** 12          # записването в GitHub го прави novi.py
E.send_alert = lambda *a, **k: None
E.save_all_states = lambda: None
E.git_commit = lambda *a, **k: None
E.log = log
FAILED = []


def _note_failed(base, day, kind):
    FAILED.append(f"списък {E.bg(day)} вид {kind or 'всички'}")


def _wait_server(url):
    """Сайтът отказва поредно: една пауза от 2 мин и проба; ако пак - този източник се отбелязва като неуспешен
    (без безкрайно чакане - продължава със следващия съд)."""
    log(f"  пауза 2 мин: {E.FAILS} поредни отказа от {url.split('/')[2]}")
    time.sleep(120)
    try:
        r = E.S.get(url, timeout=120)
        if r.status_code == 200 and r.content:
            E.FAILS = 0
            return
    except Exception:  # noqa
        pass
    FAILED.append(f"сайтът отказва ({url.split('/')[2]})")
    E.STOP = True


E.note_failed = _note_failed
E.wait_server = _wait_server
COURTS = json.loads((ROOT / "courts.json").read_text(encoding="utf-8"))
E.COURTS = COURTS


ROWS = [0]
_orig_list_period = E.list_period


def _list_period(base, d1, d2):
    r = _orig_list_period(base, d1, d2)
    ROWS[0] += len(r)
    return r


E.list_period = _list_period


def run_epep(c):
    base = COURTS[c]
    FAILED.clear()
    E.STOP, E.FAILS = False, 0
    ROWS[0] = 0
    store = E.Store(c)
    before = len(store.done)
    today = dt.date.today()
    start = today - dt.timedelta(days=DAYS - 1)
    d2, ok = today, True
    while d2 >= start:
        d1 = max(start, d2 - dt.timedelta(days=6))
        if not E.process_week(c, base, store, d1, d2):
            ok = False
            break
        d2 = d1 - dt.timedelta(days=1)
    store.flush()
    rows, new = ROWS[0], len(store.done) - before
    err = "; ".join(dict.fromkeys(FAILED))[:300]
    return ok and not FAILED and not E.STOP, rows, new, err


# ---------------- ВКС / ВАС (supreme.py като отделен процес) ----------------
DAY_RX = re.compile(r"^(vks|vas) (\d{4}-\d\d-\d\d): актове (\d+), нови (\d+)", re.M)


def run_supreme(src):
    """Пуска supreme.py <src> (обхожда последните 21 дни) и проверява, че всеки от последните DAYS дни е минат."""
    if src == "vks":
        folder = VKS_DIR
    else:
        folder = ROOT / "vas_lib"
    script = folder / "supreme.py"
    if not script.exists():
        return False, 0, 0, f"няма {script}"
    env = dict(os.environ, MAX_MINUTES="90", NO_GIT="1", LOGFILE="")
    env.pop("LOGFILE")
    if src == "vas":
        env["PAUSE"] = os.environ.get("VAS_PAUSE", "3.0")
    try:
        p = subprocess.run([sys.executable, str(script), src], cwd=str(folder), env=env, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=110 * 60)
        out = p.stdout + p.stderr
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") if isinstance(e.stdout, str) else ""
        return False, 0, 0, "не приключи за 110 мин"
    days = {m.group(2): (int(m.group(3)), int(m.group(4))) for m in DAY_RX.finditer(out) if m.group(1) == src}
    want = [(dt.date.today() - dt.timedelta(days=k)).isoformat() for k in range(DAYS)]
    miss = [d for d in want if d not in days]
    rows = sum(v[0] for v in days.values())
    new = sum(v[1] for v in days.values())
    err = ""
    if miss:
        err = f"необходени дни: {', '.join(miss[:5])}{' …' if len(miss) > 5 else ''}"
    if "СПРЯ" in out or "Traceback" in out:
        err = (err + "; " if err else "") + (out.strip().splitlines() or [""])[-1][:200]
    return not miss and "Traceback" not in out, rows, new, err


def run_cjeu():
    script = ROOT / "cjeu.py"
    if not script.exists():
        return False, 0, 0, "няма cjeu.py"
    p = subprocess.run([sys.executable, str(script)], cwd=str(ROOT), env=dict(os.environ, MAX_MINUTES="30",
                       **({"NO_GIT": "1", "NEW_DAYS": str(DAYS)} if MODE == "laptop" else {})),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40 * 60)
    out = p.stdout + p.stderr
    m = re.findall(r"нови\s+(\d+)", out)
    return p.returncode == 0, 0, int(m[-1]) if m else 0, ("" if p.returncode == 0 else out.strip()[-200:])


EXTRA = {"laptop": ["vks", "vas", "cjeu"], "github": ["vas", "cjeu"]}[MODE]


def sources():
    return list(COURTS) + EXTRA


def run_source(s):
    try:
        if s in COURTS:
            return run_epep(s)
        if s in ("vks", "vas"):
            return run_supreme(s)
        if s == "cjeu":
            return run_cjeu()
    except Exception as e:  # noqa
        log(f"{s}: ГРЕШКА {type(e).__name__}: {e}")
        traceback.print_exc()
        return False, 0, 0, f"{type(e).__name__}: {e}"[:300]
    return False, 0, 0, "непознат източник"


# ---------------- състояние ----------------
def load():
    try:
        return json.loads(STATE_F.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"pass_start": None, "pass_end": None, "done": [], "cov": {}, "hist": {}, "report_shown": None,
                "alarm_shown": None, "passes": []}


def save(st):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = STATE_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATE_F)


def due(st):
    if st.get("pass_start") and not st.get("pass_end"):
        return True                                  # прекъснато обхождане - продължава
    pe = parse(st.get("pass_end"))
    return pe is None or now() - pe >= dt.timedelta(hours=EVERY_H)


def time_ok():
    return DEADLINE is None or time.time() < DEADLINE - 120


def do_pass(st, commit=None):
    """Едно обхождане (или продължение на прекъснато). Връща True, ако е приключило."""
    if not st.get("pass_start") or st.get("pass_end"):
        st.update(pass_start=iso(now()), pass_end=None, done=[], retried=[])
        log(f"=== ново обхождане: {len(sources())} източника, {DAYS} дни назад ===")
    else:
        log(f"=== продължение на обхождането от {st['pass_start']} ({len(st['done'])}/{len(sources())} готови) ===")
    day = dt.date.today().isoformat()
    last_commit = time.time()
    todo = [s for s in sources() if s not in st["done"]]
    for s in todo:
        if not time_ok():
            log("времето на пазача свършва - продължава в следващия")
            return False
        is_retry = False
        t0 = time.time()
        ok, rows, new, err = run_source(s)
        c = st["cov"].setdefault(s, {})
        c["try"] = iso(now())
        c.setdefault("first", c["try"])
        c["last_ok_try"] = ok
        c["rows"], c["new"] = rows, new
        c["sec"] = int(time.time() - t0)
        if ok:
            c["ok"] = c["try"]
            c["err"] = ""
        else:
            c["err"] = err or "неуспешно"
        st["hist"].setdefault(day, {})
        st["hist"][day][s] = st["hist"][day].get(s, 0) + new
        if is_retry:
            st.setdefault("retried", []).append(s)
        else:
            st["done"].append(s)
        log(f"{s}: {'ОК' if ok else 'НЕУСПЕШНО'} - с файл {rows}, нови {new}{' - ' + err if err else ''} ({c['sec']} сек)")
        save(st)
        if commit and time.time() - last_commit > 5 * 60:
            commit(f"Нови актове: междинно ({len(st['done'])}/{len(sources())})")
            last_commit = time.time()
    # неуспелите от това обхождане - още веднъж в края
    for s in [s for s in sources() if s in st["done"] and not st["cov"].get(s, {}).get("last_ok_try")
              and s not in st.get("retried", [])]:
        if not time_ok():
            return False
        ok, rows, new, err = run_source(s)
        c = st["cov"][s]
        c["try"], c["last_ok_try"] = iso(now()), ok
        if ok:
            c["ok"], c["err"] = c["try"], ""
            c["rows"], c["new"] = rows, new
            st["hist"].setdefault(day, {})
            st["hist"][day][s] = st["hist"][day].get(s, 0) + new
        else:
            c["err"] = err or c.get("err") or "неуспешно"
        st.setdefault("retried", []).append(s)
        log(f"{s} (втори опит): {'ОК' if ok else 'НЕУСПЕШНО'}")
        save(st)
    st["pass_end"] = iso(now())
    bad = [s for s in sources() if not st["cov"].get(s, {}).get("last_ok_try")]
    st.setdefault("passes", []).append({"start": st["pass_start"], "end": st["pass_end"], "bad": bad,
                                        "new": sum(st["cov"].get(s, {}).get("new", 0) for s in sources())})
    st["passes"] = st["passes"][-60:]
    for d in sorted(st["hist"])[:-40]:
        del st["hist"][d]
    save(st)
    log(f"=== обхождането приключи: неуспешни {len(bad)}: {', '.join(bad) or 'няма'} ===")
    return True


# ---------------- отчет и тревога ----------------
def names():
    try:
        return json.loads(NAMES_F.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def problems(st):
    """Истинските проблеми: (източник, от кога няма успешно обхождане, последна грешка)."""
    out = []
    t = now()
    for s in sources():
        c = st["cov"].get(s, {})
        ok = parse(c.get("ok"))
        tried = parse(c.get("try"))
        if tried is None:
            continue                                  # още не е опитван (нов източник) - не е проблем
        ref = ok or parse(c.get("first")) or tried    # никога успешно: броим от първия опит
        if t - ref > dt.timedelta(hours=ALARM_H):
            out.append((s, ok, c.get("err", "")))
    pe, ps = parse(st.get("pass_end")), parse(st.get("pass_start"))
    if ps and not pe:                                 # тече обхождане
        stalled = t - ps > dt.timedelta(hours=ALARM_H)
    else:                                             # няма ново обхождане след последното
        stalled = pe is not None and t - pe > dt.timedelta(hours=ALARM_H)
    return out, stalled


def build_report(st):
    nm = names()
    prob, stalled = problems(st)
    t = now()
    days = sorted(st.get("hist", {}))[-REPORT_DAYS:]
    srcs = sources()
    total_new = sum(sum(st["hist"][d].values()) for d in days)
    ok_days = []
    for p in st.get("passes", []):
        e = parse(p["end"])
        if e and t - e <= dt.timedelta(days=REPORT_DAYS):
            ok_days.append(p)
    where = "лаптопа" if MODE == "laptop" else "GitHub (резерва)"
    if prob or stalled:
        head = f"<h1 class=bad>Има проблем</h1>"
    else:
        head = f"<h1 class=ok>Всичко върви нормално</h1>"
    lines = [head, f"<p>Ежедневно обхождане на новите актове на {where}. Отчет към {local(t)} ч.</p><ul>"]
    if stalled:
        lines.append(f"<li class=bad><b>Обхождането не е вървяло повече от {ALARM_H} часа.</b> Последно: "
                     f"{local(parse(st.get('pass_end') or st.get('pass_start')))}.</li>")
    lines.append(f"<li>Последните {REPORT_DAYS} дни: {len(ok_days)} пълни обхождания на всички {len(srcs)} източника, "
                 f"{total_new} нови акта.</li>")
    if st.get("pass_end"):
        lines.append(f"<li>Последното обхождане приключи на {local(parse(st['pass_end']))} ч.</li>")
    elif st.get("pass_start"):
        lines.append(f"<li>Сега тече обхождане от {local(parse(st['pass_start']))} ч. ({len(st.get('done', []))}/{len(srcs)}).</li>")
    lines.append("</ul>")
    if prob:
        lines.append(f"<h2 class=bad>Необходени повече от {ALARM_H} часа ({len(prob)})</h2><table><tr><th>Съд</th>"
                     "<th>Последно успешно</th><th>Причина</th></tr>")
        for s, ok, err in prob:
            lines.append(f"<tr><td>{html.escape(nm.get(s, s))}</td><td>{local(ok) if ok else 'никога'}</td>"
                         f"<td>{html.escape(err)}</td></tr>")
        lines.append("</table>")
    lines.append("<h2>Нови актове по дни</h2><table><tr><th>Ден</th><th>Нови</th><th>Съдилища с нови</th></tr>")
    for d in reversed(days):
        v = st["hist"][d]
        lines.append(f"<tr><td>{d[8:10]}.{d[5:7]}.{d[:4]}</td><td>{sum(v.values())}</td><td>{sum(1 for x in v.values() if x)}</td></tr>")
    lines.append("</table><h2>Всички източници</h2><table><tr><th>Съд</th><th>Последно успешно</th><th>Последно с файл / нови</th><th>Бележка</th></tr>")
    for s in srcs:
        c = st["cov"].get(s, {})
        cls = " class=bad" if any(p[0] == s for p in prob) else ""
        lines.append(f"<tr{cls}><td>{html.escape(nm.get(s, s))}</td><td>{local(parse(c['ok'])) if c.get('ok') else '-'}</td>"
                     f"<td>{c.get('rows', '')} / {c.get('new', '')}</td><td>{html.escape(c.get('err', ''))}</td></tr>")
    lines.append("</table>")
    css = ("body{font-family:Segoe UI,Arial,sans-serif;max-width:980px;margin:24px auto;padding:0 16px;color:#1c1f24}"
           "h1.ok{color:#2f5d3a}h1.bad,h2.bad,li.bad{color:#9a3b2e}table{border-collapse:collapse;width:100%;margin:8px 0 20px}"
           "td,th{border-bottom:1px solid #e2dfd7;padding:5px 8px;text-align:left;font-size:14px}tr.bad td{background:#f6e3df}")
    page = f"<!doctype html><html lang=bg><meta charset=utf-8><title>Отчет - нови актове</title><style>{css}</style><body>{''.join(lines)}</body></html>"
    REPORT_F.write_text(page, encoding="utf-8")
    return prob, stalled, page


def maybe_show(st, startup=False):
    """Лаптоп: отваря отчета на всеки 5 дни при пускане; при проблем - веднага (най-много веднъж на ден)."""
    prob, stalled, page = build_report(st)
    t = now()
    shown = parse(st.get("report_shown"))
    alarm = parse(st.get("alarm_shown"))
    show = False
    if (prob or stalled) and (alarm is None or t - alarm > dt.timedelta(hours=20)):
        show = True
        st["alarm_shown"] = iso(t)
    elif startup and (shown is None or t - shown >= dt.timedelta(days=REPORT_DAYS)):
        show = True
    if show:
        st["report_shown"] = iso(t)
        save(st)
        try:
            os.startfile(str(REPORT_F))         # отваря се в браузъра (Windows)
        except Exception as e:  # noqa
            log("отчетът не се отвори:", e)


def laptop_loop():
    (ROOT / "pid.txt").write_text(str(os.getpid()))
    st = load()
    maybe_show(st, startup=True)
    while True:
        st = load()
        if due(st):
            try:
                do_pass(st)
            except Exception as e:  # noqa
                log("ГРЕШКА в обхождането:", type(e).__name__, e)
                traceback.print_exc()
            st = load()
            maybe_show(st)
        time.sleep(600)
        st = load()
        maybe_show(st)


if __name__ == "__main__":
    if MODE == "laptop":
        laptop_loop()
    elif len(sys.argv) > 1 and sys.argv[1] == "report":
        print(build_report(load())[2][:2000])
    else:
        print("github режим: викайте keeper.py")
