# -*- coding: utf-8 -*-
"""ПАЗАЧ - резервата в GitHub за новите актове (21.12.2026).

Тече ~5 ч 40 мин (keeper.yml), после workflow-ът пуска заместник. През това време:
  - на всеки 10 мин: жив ли е вторият пазач (watch.yml) - ако не, го пуска;
  - ако е време (24 ч след последното обхождане или има прекъснато) - обхожда (novi.do_pass);
  - имейл: тревога при истински проблем (най-много веднъж на 20 ч) и отчет на всеки 10 дни.
Не зависи от разписанието на GitHub: разписанието само вдига пазачите, ако и двата са спрели.
"""
import datetime as dt
import json
import os
import re
import smtplib
import time
from email.mime.text import MIMEText

import requests

T0 = time.time()
LIMIT = float(os.environ.get("KEEPER_MIN", "340")) * 60
os.environ["NOVI_MODE"] = "github"
os.environ["NOVI_DEADLINE"] = str(T0 + LIMIT - 300)
import novi  # noqa: E402

R = os.environ.get("GITHUB_REPOSITORY", "")
RUN = os.environ.get("GITHUB_RUN_ID", "")
H = {"Authorization": f"Bearer {os.environ.get('GH_TOKEN', '')}", "Accept": "application/vnd.github+json"}
API = f"https://api.github.com/repos/{R}"


def alive(wf):
    n = 0
    for status in ("in_progress", "queued", "pending", "waiting"):
        try:
            r = requests.get(f"{API}/actions/workflows/{wf}/runs", headers=H,
                             params={"status": status, "per_page": 20}, timeout=30)
            n += sum(1 for x in r.json().get("workflow_runs", []) if str(x["id"]) != RUN)
        except Exception as e:  # noqa
            novi.log("проверка на", wf, "не стана:", e)
            return True                       # при съмнение - не пускаме втори
    return n > 0


def dispatch(wf):
    try:
        r = requests.post(f"{API}/actions/workflows/{wf}/dispatches", headers=H, json={"ref": "main"}, timeout=30)
        novi.log(f"пуснат {wf}: {r.status_code}")
    except Exception as e:  # noqa
        novi.log(f"{wf} не тръгна:", e)


def commit(msg):
    novi.E.push_safe(["data", "state", "vas_lib", "ОТЧЕТ.html", "log.txt", "reports"], msg)


def mail(subject, body):
    sender, to, pw = os.environ.get("MAIL_FROM"), os.environ.get("MAIL_TO"), os.environ.get("GMAIL_APP_PASSWORD")
    if not (sender and to and pw):
        novi.log("няма данни за имейл")
        return False
    try:
        m = MIMEText(body, "plain", "utf-8")
        m["Subject"], m["From"], m["To"] = subject, sender, to
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
            s.login(sender, pw.replace(" ", ""))
            s.send_message(m)
        novi.log("имейл:", subject)
        return True
    except Exception as e:  # noqa
        novi.log("имейлът не тръгна:", e)
        return False


def text_of(page):
    t = re.sub(r"</(h1|h2|li|tr|p)>", "\n", page)
    t = re.sub(r"</t[dh]>", "  |  ", t)
    t = re.sub(r"<style.*?</style>|<[^>]+>", "", t, flags=re.S)
    return re.sub(r"\n\s*\n+", "\n", t).strip()


def notify():
    st = novi.load()
    prob, stalled, page = novi.build_report(st)
    t = novi.now()
    link = f"https://github.com/{R}/blob/main/ОТЧЕТ.html"
    alarm = novi.parse(st.get("mail_alarm"))
    rep = novi.parse(st.get("mail_report"))
    if (prob or stalled) and (alarm is None or t - alarm > dt.timedelta(hours=20)):
        names = novi.names()
        lines = [f"- {names.get(s, s)}: последно успешно {novi.local(ok) if ok else 'никога'}; {err}" for s, ok, err in prob]
        body = ("Резервата в GitHub за новите актове има проблем.\n\n"
                + ("Обхождането не е вървяло повече от 48 часа.\n" if stalled else "")
                + (f"Необходени повече от 48 часа ({len(prob)}):\n" + "\n".join(lines) if prob else "")
                + f"\n\nОтчет: {link}\n")
        if mail("Архив: ПРОБЛЕМ - новите актове (GitHub)", body):
            st["mail_alarm"] = novi.iso(t)
    if rep is None or t - rep >= dt.timedelta(days=10):
        if mail("Архив: отчет на 10 дни - новите актове (GitHub)", text_of(page)[:6000] + f"\n\n{link}\n"):
            st["mail_report"] = novi.iso(t)
    novi.save(st)


def _heartbeat():
    """На всеки 10 мин записва log.txt и състоянието - да се вижда докъде е стигнал и при дълъг съд."""
    import threading

    def run():
        while True:
            time.sleep(600)
            try:
                novi.E.push_safe(["log.txt", "state/novi.json"], "Нови актове: ход")
            except Exception as e:  # noqa
                novi.log("записът на хода не стана:", e)
    threading.Thread(target=run, daemon=True).start()


def main():
    novi.log(f"--- пазач {RUN}: до {LIMIT / 60:.0f} мин ---")
    _heartbeat()
    last_save = 0
    while time.time() < T0 + LIMIT - 600:
        if not alive("watch.yml"):
            novi.log("вторият пазач не е жив - пускам го")
            dispatch("watch.yml")
        st = novi.load()
        if novi.due(st):
            novi.do_pass(st, commit=commit)
            commit("Нови актове: обхождане")
        notify()
        if time.time() - last_save > 3600:
            commit("Нови актове: пазач")
            last_save = time.time()
        time.sleep(min(600, max(0, T0 + LIMIT - 600 - time.time())))
    commit("Нови актове: край на пазача")
    novi.log("--- пазачът приключи - workflow-ът пуска заместник ---")


if __name__ == "__main__":
    main()
