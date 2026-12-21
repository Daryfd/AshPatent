import re
from collections import Counter

TERMS = [
    (
        "coal fly ash",
        "зола-унос",
        "золы-уноса",
        "fly ash",
        "fly-ash",
        "flyash",
        "летучая зола",
    ),
    ("bottom ash", "bottom-ash", "донная зола", "донной золы"),
    (
        "coal ash",
        "coal-ash",
        "угольная зола",
        "угольной золы",
        "coal combustion ash",
        "coal fly ash",
    ),
    (
        "rare earth elements",
        "rare earth",
        "rare-earth",
        "редкозем",
        "рэе",
        "рзэ",
        "ree",
    ),
    ("alumina", "глинозем", "aluminium oxide", "aluminum oxide"),
    ("geopolymer", "геополимер"),
    ("cenosphere", "микросфер", "microsphere"),
    ("concrete and aggregates", "aggregates", "concrete", "бетон", "заполнител"),
    ("brick", "кирпич"),
    ("sorbent", "сорбент"),
    ("recycling", "переработк"),
    ("ash and slag", "ash slag", "золошлак", "тэс"),
]
TOPICS = [
    "",
    "",
    "",
    "Редкоземельные элементы",
    "",
    "Геополимеры",
    "Микросферы",
    "Бетон и заполнители",
    "Кирпич",
    "Сорбенты",
    "Переработка",
    "Золошлаки ТЭС",
]


def norm(t):
    return t.casefold().replace("ё", "е").strip()


NUMBER = re.compile(
    r"(?<![a-z0-9])[a-z]{2}[ -]?[0-9]+[ -]?[a-z][0-9]?(?![a-z0-9])", re.I | re.ASCII
)


def numbers(text):
    return list(
        dict.fromkeys(
            re.sub("[ -]", "", m.group().upper()) for m in NUMBER.finditer(text)
        )
    )


def source_url(number, url):
    if (
        re.fullmatch(r"[A-Z]{2}[0-9]+[A-Z][0-9]?", number)
        and url == f"https://patents.google.com/patent/{number}/en"
    ):
        return url
    return ""


ALIASES = {
    norm(t): topic
    for terms, topic in zip(TERMS, TOPICS)
    if topic
    for t in (*terms, topic)
}
for term in ("geopolymer", "cenosphere", "microsphere", "sorbent", "brick"):
    ALIASES[term + "s"] = ALIASES[term]


def matches(terms, text):
    return any(
        re.search(r"(?<!\w)" + re.escape(t) + (r"(?!\w)" if t == "ree" else ""), text)
        for t in terms
    )


def enrich(r):
    n = r["publication_number"]
    r["url"] = source_url(n, r.get("url"))
    kind = "Публикация"
    if re.fullmatch(r"((US|EP|WO)\d+A[12]|(CN|JP|KR|RU)\d+A)", n):
        kind = "Публикация заявки"
    elif re.fullmatch(r"(US\d+(A|B[12])|RU\d+C[12]|(EP|KR)\d+B1|CA\d+C|CN\d+[BC])", n):
        kind = "Выданный патент"
    review = r["screening"] != "Угольное сырье в названии"
    r.update(
        kind=kind,
        review=review,
        relevance="Ручная проверка" if review else "Вероятно релевантно",
    )


def stats(rows):
    def counts(key, length=None):
        return Counter(r[key][:length] or "Не указано" for r in rows)

    return dict(
        total=len(rows),
        topics=counts("search_topic"),
        regions=counts("jurisdiction"),
        years=counts("publication_date", 4),
        owners=dict(counts("original_assignee").most_common(10)),
        review=sum(r["review"] for r in rows),
        favorites=sum(r["favorite"] for r in rows),
    )


def lookup(name, args, s):
    q = norm(args.get("q", ""))
    if name == "changes":
        return [
            h for h in s["history"] if h["kind"] == "Изменены" and q.upper() in h["id"]
        ][:5]
    if name not in ("search", "compare", "statistics"):
        return {"error": "Недоступное действие"}
    ids = numbers(q)
    if name == "compare" and len(ids) > 6:
        return {
            "error": "Укажите до шести номеров",
            "requested_ids": ids,
            "found_ids": [],
            "missing_ids": [],
            "comparable": False,
        }
    if ids:
        q = NUMBER.sub(" ", q).strip(" ,;:()")
    topic = norm(args.get("topic", ""))
    topic = norm(ALIASES.get(topic, topic))
    groups = [i for i, g in enumerate(TERMS) if matches(g, q)]
    if 0 in groups and 2 in groups and "coal fly ash" in q:
        groups.remove(2)
    rows = []
    direct = category = literal = 0
    for r in s["rows"]:
        if ids and r["publication_number"] not in ids:
            continue
        if topic not in norm(r["search_topic"]):
            continue
        if any(
            norm(args.get(k, "")) not in norm(r[field])
            for k, field in [
                ("owner", "original_assignee"),
                ("region", "jurisdiction"),
            ]
        ):
            continue
        if (
            not args.get("start", "")
            <= r["publication_date"]
            <= (args.get("end") or "9999-12-31")
        ):
            continue
        title = norm(r["title"])
        exact = matches([q], title) if q == "ree" else bool(q and q in title)
        thematic = bool(
            (args.get("topic") and not q)
            or (
                q
                and (
                    norm(ALIASES.get(q, q)) == norm(r["search_topic"])
                    or any(TOPICS[i] and TOPICS[i] == r["search_topic"] for i in groups)
                )
            )
        )
        hit = exact or bool(groups and all(matches(TERMS[i], title) for i in groups))
        if name == "compare":
            if r["publication_number"] not in ids:
                continue
        elif not (
            hit
            or thematic
            or (
                not groups
                and all(
                    w
                    in norm(
                        " ".join(
                            r[k]
                            for k in (
                                "title",
                                "publication_number",
                                "application_number",
                                "original_assignee",
                                "inventor",
                                "search_topic",
                                "title_ru",
                                "jurisdiction",
                                "screening",
                                "publication_date",
                            )
                        )
                    )
                    for w in q.split()
                )
            )
        ):
            continue
        direct += hit
        category += thematic
        literal += exact
        rows.append(dict(r, title_match=hit, category_match=thematic, literal=exact))
    if name == "statistics":
        return stats(rows)
    rows.sort(key=lambda r: (r["literal"], r["title_match"]), reverse=True)
    page = 1 if name == "compare" else max(1, int(args.get("page", 1)))
    available = {r["publication_number"] for r in s["rows"]}
    found = [n for n in ids if any(r["publication_number"] == n for r in rows)]
    metadata = {}
    if ids or name == "compare":
        metadata = dict(
            requested_ids=ids,
            found_ids=found,
            missing_ids=[n for n in ids if n not in available],
        )
    if name == "compare":
        metadata["comparable"] = len(found) >= 2
    fields = "publication_number url kind title publication_date search_topic relevance title_match category_match literal"
    if name == "compare":
        fields += " inventor original_assignee priority_date filing_date"
    records = [
        dict(
            {k: r[k] for k in fields.split() if k != "url"},
            url=source_url(r["publication_number"], r.get("url")),
        )
        for r in rows[(page - 1) * 10 : page * 10]
    ]
    return dict(
        **metadata,
        total=len(rows),
        direct=direct,
        literal=literal,
        category=category,
        page=page,
        pages=(len(rows) + 9) // 10,
        records=records,
    )
