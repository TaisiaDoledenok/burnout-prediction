"""Условная симуляция цифрового следа. Планы эпизодов доступны только для аудита."""

from dataclasses import dataclass

import numpy as np


@dataclass
class Episode:
    kind: str
    anchor: int
    leads: dict[str, int]
    strength: float
    autopilot: bool = False
    loss: bool = False
    anomaly: int | None = None
    spike: float = 1.0

    def effects(self, week, cfg):
        offset = week - self.anchor
        if self.kind == "survey":
            fade = max(0, offset - cfg["peak_weeks"] + 1)
            tail = max(0, 1 - fade / (cfg["fade_weeks"] + 1))
        else:
            tail = float(offset <= 0)
        # Первое изменение в назначенную неделю, максимум в неделю 0.
        return {
            key: self.strength * tail * np.clip((offset + lead + 1) / (lead + 1), 0, 1)
            for key, lead in self.leads.items()
        }


def plan_episodes(teachers, answers, open_weeks, cfg, seed):
    """answers — пары (user_id, индекс недели, уровень), в произвольном порядке."""
    rng = np.random.default_rng([seed, 831])
    first, surveyed = {}, set()
    for uid, week, level in answers:
        surveyed.add(uid)
        if level >= 2:
            first[uid] = min(week, first.get(uid, week))

    plans, controls = {}, []
    max_lead = max(hi for _, hi in cfg["leads"].values())
    for t in teachers:
        uid = t["user_id"]
        if not t["profile"].startswith("burnout"):
            if uid in surveyed and uid not in first:
                controls.append(t)
            continue
        if uid not in first or first[uid] - t["hire_week"] < max_lead:
            continue  # нет полной предыстории, не изобретаем данные до приёма
        anchor = first[uid]
        leads = {k: int(rng.integers(lo, hi + 1)) for k, (lo, hi) in cfg["leads"].items()}
        ep = Episode("survey", anchor, leads, float(rng.uniform(0.55, 1.0)))
        ep.autopilot = rng.random() < cfg["autopilot_share"]
        ep.loss = rng.random() < cfg["loss_of_interest_share"]
        candidates = [w for w in open_weeks if anchor - 6 <= w < anchor]
        if candidates and rng.random() < cfg["anomaly_share"]:
            ep.anomaly = int(rng.choice(candidates))
            ep.spike = float(rng.choice([0.25, 2.5]))
        plans[uid] = ep

    # Эпизоды заканчиваются восстановлением. Анкеты и скрытая траектория не меняются.
    patterns = {
        "deadline": ("workload", "evening", "weekend", "substitutions"),
        "routine": ("diversity", "short_messages"),
        "time_shortage": ("journal_delay", "clubs", "short_messages"),
    }
    lo, hi = cfg["false_duration"]
    for i in rng.permutation(len(controls))[:round(len(controls) * cfg["false_share"])]:
        t = controls[i]
        duration = int(rng.integers(lo, hi + 1))
        ends = [
            w for w in open_weeks if w >= t["hire_week"] + duration
            and all(j in open_weeks and t["employed"][j] for j in range(w - duration + 1, w + 2))
        ]
        if not ends:
            continue
        kind = str(rng.choice(list(patterns)))
        plans[t["user_id"]] = Episode(
            kind, int(rng.choice(ends)), dict.fromkeys(patterns[kind], duration - 1),
            float(rng.uniform(0.65, 1.0)), autopilot=kind == "routine",
        )
    return plans


def apply_effects(m, ep, week, cfg):
    """Изменяем интенсивности генерации, сохраняя случайность наблюдений."""
    fx = ep.effects(week, cfg)
    load = fx.get("workload", 0)
    routine = fx.get("diversity", 0)
    m["subs"] *= 1 + 2.5 * fx.get("substitutions", 0)
    m["events"] *= 1 + 1.3 * load
    m["evening"] += (1 - m["evening"]) * 0.45 * fx.get("evening", 0)
    m["weekend"] += 2.5 * fx.get("weekend", 0)
    m["chars"] *= 1 - 0.5 * fx.get("short_messages", 0)
    m["delay"] += 150 * fx.get("journal_delay", 0)
    m["routine"] = routine
    if ep.autopilot:
        m["autopilot"] = routine
    if ep.loss:
        m["optional"] *= 1 - 0.85 * routine
        m["msgs"] *= 1 - 0.4 * routine
    club = cfg["club_withdrawal"]
    if club["enabled"]:
        m["clubs"] *= 1 - club["reduction"] * fx.get("clubs", 0)
    if week == ep.anomaly:
        m["actions"] *= ep.spike
