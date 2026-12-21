"""Проверка карточек и подготовка отчета одного запуска."""

import re
from collections import Counter
from analytics_local import numbers, source_url, norm

STATUSES = (
    "подтверждено источником",
    "противоречит источнику",
    "недостаточно данных",
    "предположение",
)


def count_claims(answer):
    lines = answer.splitlines()
    for i, line in enumerate(lines):
        if (
            norm(line.strip("| ").split("|")[0].strip("* ")) != "утверждение"
            or "|" not in line
        ):
            continue
        if i + 1 >= len(lines) or not re.fullmatch(
            r"\|?(?:\s*:?-{2,}:?\s*\|){2}\s*:?-{2,}:?\s*\|?", lines[i + 1].strip()
        ):
            return answer, {}, "Не удалось проверить разделитель таблицы утверждений."
        counts = Counter()
        for row in lines[i + 2 :]:
            if "|" not in row:
                break
            cells = [norm(c.strip(" *")) for c in row.strip(" |").split("|")]
            if len(cells) != 3 or not cells[0] or cells[1] not in STATUSES:
                return answer, {}, "Не удалось проверить формат таблицы утверждений."
            counts[cells[1]] += 1
        if not counts:
            return answer, {}, "Нет строк для подсчета утверждений."
        yes, no, unknown, assumed = (counts[k] for k in STATUSES)
        summary = (
            f"Всего утверждений — {sum(counts.values())}. Подтверждено — {yes}, "
            f"не подтверждено — {unknown + assumed} (недостаточно данных — {unknown}, "
            f"предположений — {assumed}), опровергнуто — {no}."
        )
        return (
            "\n".join(lines[i : i + 2 + sum(counts.values())]) + "\n\n" + summary,
            dict(counts),
            "",
        )
    return answer, {}, ""


def check_sources(log, question, answer):
    sources, coverage = {}, {}
    missing = set()
    warnings = []
    for event in log:
        result = event["result"]
        if isinstance(result, dict) and result.get("error"):
            warnings.append(result["error"])
        if event["tool"] not in ("search", "compare") or "records" not in result:
            continue
        missing.update(result.get("missing_ids", []))
        query = tuple(sorted((k, v) for k, v in event["query"].items() if k != "page"))
        total, seen = coverage.setdefault(
            (event["tool"], query), (result["total"], set())
        )
        for row in result["records"]:
            n = row["publication_number"]
            seen.add(n)
            sources[n] = source_url(n, row.get("url"))
        if event["tool"] == "compare" and not result["comparable"]:
            warnings.append("Для сравнения получено меньше двух публикаций.")
    if any(len(seen) < total for total, seen in coverage.values()):
        warnings.append("Неполный охват результатов поиска. Получены не все карточки.")
    requested = set(numbers(question))
    absent = sorted((missing & requested) - sources.keys())
    unverified = []
    for line in re.split(r"[\n.!?;]", answer):
        for n in numbers(line):
            if n in sources:
                continue
            if n in absent and re.search(
                r"отсутств|не найден|не обнаруж|нет в|в базе нет|не представлен",
                norm(line),
            ):
                continue
            unverified.append(n)
    unverified = sorted(set(unverified))
    if unverified:
        warnings.append("Не подтверждены инструментами — " + ", ".join(unverified))
    unchecked = sorted(requested - sources.keys() - missing)
    if unchecked:
        warnings.append("Не получены запрошенные карточки — " + ", ".join(unchecked))
    return dict(
        sources=sources,
        unique_count=len(sources),
        missing_ids=absent,
        unverified_ids=unverified,
        tool_calls=len(log),
        warnings=list(dict.fromkeys(warnings)),
    )


def redact(value, key, dynamic_keys=False):
    if isinstance(value, dict):
        return {
            (redact(k, key) if dynamic_keys else k): redact(
                v, key, k in {"owners", "topics", "years", "regions"}
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v, key) for v in value]
    if not isinstance(value, str):
        return value
    value = re.sub(r"(?i)\bauthorization[\"']?\s*[:=]\s*[^\n,;]+", "[скрыто]", value)
    value = value.replace(key, "[скрыто]")
    value = re.sub(
        r"(?is)<(?:think|reasoning)>.*?(?:</(?:think|reasoning)>|$)", "", value
    )
    return re.sub(
        r"""(?i)\b(?:authorization|bearer|api[-_ ]?key|(?:access[_-]?)?token|secret|password|пароль|токен|ключ)\b["']?\s*(?:[:=]\s*|\s+)(?:(?:bearer|api-key)\s+)?["']?[^\s,;"']+""",
        "[скрыто]",
        value,
    )
