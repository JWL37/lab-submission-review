"""Сигнал ручного разбора и качество относительно известного происхождения."""

type Observation = tuple[float | None, bool]


def review(score: float | None, threshold: float) -> bool | None:
    return None if score is None else score >= threshold


def metrics(rows: list[Observation], threshold: float) -> dict:
    tp = fp = tn = fn = missing = 0
    for score, actual in rows:
        prediction = review(score, threshold)
        if prediction is None:
            missing += 1
        elif prediction:
            if actual:
                tp += 1
            else:
                fp += 1
        elif actual:
            fn += 1
        else:
            tn += 1

    def ratio(n, d):
        return n / d if d else None

    return {
        "threshold": threshold, "total": len(rows), "scored": len(rows) - missing,
        "TP": tp, "FP": fp, "TN": tn, "FN": fn,
        "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
        "F1": ratio(2 * tp, 2 * tp + fp + fn),
        "undefined": missing, "undefined_fraction": ratio(missing, len(rows)),
    }


def select_threshold(tune: list[Observation]) -> float:
    if len({actual for score, actual in tune if score is not None}) < 2:
        raise ValueError("Для настройки нужны числовые оценки обоих классов")
    candidates = {score for score, _ in tune if score is not None}
    return max(candidates, key=lambda value: (metrics(tune, value)["F1"], value))
