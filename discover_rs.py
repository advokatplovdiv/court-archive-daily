"""Намира страницата „Съдебни актове“ (/bg/N) на всеки районен съд. Една заявка на 1 сек."""
import json, re, time, requests
from bs4 import BeautifulSoup

NAMES = """211 Айтос;511 Ардино;531 Асеновград;321 Балчик;131 Белоградчик;161 Берковица;121 Благоевград;181 Ботевград;171 Брезник;212 Бургас;451 Бяла;141 Бяла Слатина;361 Велики Преслав;411 Велико Търново;521 Велинград;132 Видин;142 Враца;421 Габрово;322 Генерал Тошево;412 Горна Оряховица;122 Гоце Делчев;555 Гълъбово;541 Девин;312 Девня;561 Димитровград;323 Добрич;422 Дряново;341 Дулово;151 Дупница;413 Елена;182 Елин Пелин;231 Елхово;183 Етрополе;542 Златоград;512 Ивайловград;331 Исперих;184 Ихтиман;324 Каварна;551 Казанлък;532 Карлово;213 Карнобат;143 Кнежа;144 Козлодуй;185 Костинброд;221 Котел;513 Крумовград;332 Кубрат;133 Кула;514 Кърджали;152 Кюстендил;441 Левски;431 Ловеч;162 Лом;432 Луковит;543 Мадан;214 Малко Търново;145 Мездра;515 Момчилград;163 Монтана;215 Несебър;442 Никопол;222 Нова Загора;362 Нови Пазар;351 Омуртаг;146 Оряхово;414 Павликени;522 Пазарджик;523 Панагюрище;172 Перник;123 Петрич;524 Пещера;186 Пирдоп;443 Плевен;216 Поморие;352 Попово;313 Провадия;534 Първомай;552 Раднево;173 Радомир;333 Разград;124 Разлог;452 Русе;187 Самоков;125 Сандански;562 Свиленград;415 Свищов;188 Своге;423 Севлиево;342 Силистра;223 Сливен;189 Сливница;544 Смолян;1112 София;217 Средец;553 Стара Загора;325 Тервел;433 Тетевен;232 Тополовград;434 Троян;174 Трън;424 Трявна;343 Тутракан;353 Търговище;563 Харманли;564 Хасково;218 Царево;545 Чепеларе;444 Червен бряг;554 Чирпан;363 Шумен;233 Ямбол"""

TR = dict(zip("абвгдезийклмнопрстуфхц", "abvgdeziyklmnoprstufhc"))
TR.update({"ж": "zh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sht", "ъ": "a", "ю": "yu", "я": "ya", "ь": "y", "х": "h"})


def slugs(name):
    s = "".join(TR.get(c, c) for c in name.lower())
    base = [s.replace(" ", ""), s.replace(" ", "-")]
    extra = [b.replace("ts", "c") for b in base] + [b.replace("y", "i") for b in base] + [b.replace("h", "kh") for b in base]
    out = []
    for b in base + extra:
        if b not in out:
            out.append(b)
    return out


S = requests.Session()
res = {}
for item in NAMES.split(";"):
    code, name = item.split(" ", 1)
    found = None
    for sl in slugs(name):
        for host in (f"{sl}-rs.justice.bg", f"rs-{sl}.justice.bg"):
            try:
                r = S.get(f"https://{host}/bg", timeout=30)
                time.sleep(1)
            except Exception:
                time.sleep(1)
                continue
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            link = None
            for a in soup.find_all("a", href=True):
                t = a.get_text(" ", strip=True)
                if re.fullmatch(r"(Съдебни актове|Публикувани актове|Актове)", t) and re.search(r"/bg/\d+$", a["href"]):
                    link = a["href"]
                    break
            if not link:
                for a in soup.find_all("a", href=True):
                    if "съдебни актове" in a.get_text(" ", strip=True).lower() and ("/bg/" in a["href"] or "actove" in a["href"]):
                        link = a["href"]
                        break
            found = {"host": host, "acts": (f"https://{host}{link}" if link and link.startswith("/") else link)}
            break
        if found:
            break
    res[f"{code} {name}"] = found
    print(code, name, found, flush=True)

json.dump(res, open("rs_pages.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("намерени:", sum(1 for v in res.values() if v and v["acts"]), "от", len(res))
