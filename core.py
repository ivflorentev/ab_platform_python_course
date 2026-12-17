from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass, asdict, field
import csv
import io
import math
import random
import statistics
from uuid import uuid4


@dataclass(frozen=True)
class User:
    user_id: str
    segment: str
    score: float | None = None


@dataclass
class Allocation:
    groups: dict[str, str]
    pairs: dict[str, int]


def read_csv(text, columns):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    if reader.fieldnames != list(columns):
        raise ValueError("CSV header must be: " + ",".join(columns))
    rows = list(reader)
    if not 4 <= len(rows) <= 10000:
        raise ValueError("CSV must contain 4–10000 users")
    if any(
        None in row or any(v is None or not v.strip() for v in row.values())
        for row in rows
    ):
        raise ValueError("Missing or extra CSV values")
    ids = [row["user_id"] for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate user_id")
    return rows


def read_users(text: str) -> list[User]:
    header = next(csv.reader(io.StringIO(text.lstrip("\ufeff"))), [])
    columns = (
        ("user_id", "segment", "score")
        if header == ["user_id", "segment", "score"]
        else ("user_id", "segment")
    )
    users = []
    for row in read_csv(text, columns):
        score = float(row["score"]) if "score" in row else None
        if score is not None and (not math.isfinite(score) or abs(score) > 1e12):
            raise ValueError("score must be finite and between -1e12 and 1e12")
        users.append(User(row["user_id"], row["segment"], score))
    if len({u.segment for u in users}) > 30:
        raise ValueError("At most 30 segments are supported")
    return users


def read_outcomes(text: str) -> dict[str, int]:
    rows = read_csv(text, ("user_id", "converted"))
    if any(row["converted"] not in ("0", "1") for row in rows):
        raise ValueError("converted must be 0 or 1")
    return {row["user_id"]: int(row["converted"]) for row in rows}


class BaseSplitter(ABC):
    def split(self, users, seed):
        return self.allocate(users, seed).groups

    def allocate(self, users: list[User], seed: int) -> Allocation:
        if len(users) < 4 or len({u.user_id for u in users}) != len(users):
            raise ValueError("At least four unique users required")
        rng = random.Random(seed)
        treatment, pairs = self._treatment(users, rng)
        if len(treatment) != len(users) // 2 or not treatment <= {
            u.user_id for u in users
        }:
            raise RuntimeError("Invalid allocation")
        groups = {u.user_id: "B" if u.user_id in treatment else "A" for u in users}
        return Allocation(groups, pairs)

    @abstractmethod
    def _treatment(self, users, rng):
        pass


class RandomSplitter(BaseSplitter):
    def _treatment(self, users, rng):
        return set(rng.sample([u.user_id for u in users], len(users) // 2)), {}


class StratifiedSplitter(BaseSplitter):
    def _treatment(self, users, rng):
        strata = defaultdict(list)
        for user in users:
            strata[user.segment].append(user.user_id)
        if any(len(ids) < 4 for ids in strata.values()):
            raise ValueError("Stratified split needs at least four users per segment")
        odd = [key for key, ids in strata.items() if len(ids) % 2]
        extra = set(rng.sample(odd, len(odd) // 2))
        treatment = set()
        for key, ids in strata.items():
            treatment.update(rng.sample(ids, len(ids) // 2 + (key in extra)))
        return treatment, {}


class MatchedPairsSplitter(BaseSplitter):
    def _treatment(self, users, rng):
        if len(users) % 2:
            raise ValueError("Matched pairs needs an even number of users")
        if any(u.score is None or not math.isfinite(u.score) for u in users):
            raise ValueError("Matched pairs requires a finite score for every user")
        strata = defaultdict(list)
        for user in users:
            strata[user.segment].append(user)

        def key(user):
            return user.score, user.user_id

        pairs, leftovers = [], []
        for segment in sorted(strata):
            ordered = sorted(strata[segment], key=key)
            if len(ordered) % 2:
                leftovers.append(ordered.pop())
            pairs.extend(zip(ordered[::2], ordered[1::2]))
        leftovers.sort(key=key)
        pairs.extend(zip(leftovers[::2], leftovers[1::2]))
        treatment, pair_ids = set(), {}
        for pair_id, (first, second) in enumerate(pairs, 1):
            treatment.add(rng.choice((first.user_id, second.user_id)))
            pair_ids[first.user_id] = pair_ids[second.user_id] = pair_id
        return treatment, pair_ids


class SplitterFactory:
    @staticmethod
    def create(method):
        classes = {
            "random": RandomSplitter,
            "stratified": StratifiedSplitter,
            "matched_pairs": MatchedPairsSplitter,
        }
        if method not in classes:
            raise ValueError("Unknown split method")
        return classes[method]()


class BalanceValidator:

    def calculate(self, users, groups):
        sizes = {g: sum(v == g for v in groups.values()) for g in ("A", "B")}
        counts = defaultdict(lambda: {"A": 0, "B": 0})
        for user in users:
            counts[user.segment][groups[user.user_id]] += 1
        report = []
        for segment, count in sorted(counts.items()):
            a, b = (count[g] / sizes[g] for g in ("A", "B"))
            sd = math.sqrt((a * (1 - a) + b * (1 - b)) / 2)
            smd = abs(b - a) / sd if sd else (0.0 if a == b else None)
            report.append(
                {
                    "segment": segment,
                    "share_a": a,
                    "share_b": b,
                    "smd": smd,
                    "balanced": smd is not None and smd <= 0.1,
                }
            )
        return report

    def score_balance(self, users, groups):
        if any(u.score is None for u in users):
            return None
        a, b = ([u.score for u in users if groups[u.user_id] == g] for g in ("A", "B"))
        x, y = statistics.mean(a), statistics.mean(b)
        sd = math.sqrt((statistics.variance(a) + statistics.variance(b)) / 2)
        smd = abs(y - x) / sd if sd else (0.0 if x == y else None)
        return {
            "mean_a": x,
            "mean_b": y,
            "smd": smd,
            "balanced": smd is not None and smd <= 0.1,
        }


class BinaryAnalyzer:
    def analyze(self, users, groups, outcomes, method, pairs=None):
        if set(outcomes) != set(groups) or any(
            v not in (0, 1) for v in outcomes.values()
        ):
            raise ValueError("Exactly one binary outcome per assigned user is required")
        if method == "matched_pairs":
            return self._paired(groups, outcomes, pairs)
        strata = defaultdict(lambda: {"A": [], "B": []})
        for u in users:
            key = u.segment if method == "stratified" else "all"
            strata[key][groups[u.user_id]].append(outcomes[u.user_id])
        control = treatment = variance = 0.0
        adequate = True
        for arms in strata.values():
            group_a, group_b = arms["A"], arms["B"]
            weight = (len(group_a) + len(group_b)) / len(users)
            control += weight * statistics.mean(group_a)
            treatment += weight * statistics.mean(group_b)
            variance += weight**2 * (
                statistics.variance(group_a) / len(group_a)
                + statistics.variance(group_b) / len(group_b)
            )
            for group in (group_a, group_b):
                successes = sum(group)
                if min(successes, len(group) - successes) < 5:
                    adequate = False
        effect = treatment - control
        se = math.sqrt(variance)
        normal = statistics.NormalDist()
        z = normal.inv_cdf(0.975)
        infer = adequate and se > 0
        return {
            "control": control,
            "treatment": treatment,
            "effect": effect,
            "lift": effect / control if control else None,
            "p_value": math.erfc(abs(effect / se) / math.sqrt(2)) if infer else None,
            "ci_low": effect - z * se if infer else None,
            "ci_high": effect + z * se if infer else None,
            "warning": (
                None
                if infer
                else "Too few successes/failures for normal approximation; descriptive results only."
            ),
        }

    def _paired(self, groups, outcomes, pairs):
        if not pairs or set(pairs) != set(groups):
            raise ValueError("Missing pair IDs")
        paired = defaultdict(list)
        for user_id, pair_id in pairs.items():
            paired[pair_id].append(user_id)
        if any(
            len(ids) != 2 or {groups[i] for i in ids} != {"A", "B"}
            for ids in paired.values()
        ):
            raise ValueError("Each pair must contain exactly one A and one B")
        differences = []
        control_total = treatment_total = 0
        for ids in paired.values():
            control_id, treatment_id = sorted(ids, key=groups.get)
            control_total += outcomes[control_id]
            treatment_total += outcomes[treatment_id]
            differences.append(outcomes[treatment_id] - outcomes[control_id])
        n = len(differences)
        positive, negative = differences.count(1), differences.count(-1)
        discordant = positive + negative
        p_value = min(
            1.0,
            2
            * sum(math.comb(discordant, k) for k in range(min(positive, negative) + 1))
            / (2**discordant),
        )
        control, treatment = control_total / n, treatment_total / n
        effect = statistics.mean(differences)
        se = math.sqrt(statistics.variance(differences) / n) if n > 1 else 0
        infer = n >= 30 and discordant >= 10 and se > 0
        margin = statistics.NormalDist().inv_cdf(0.975) * se
        return {
            "control": control,
            "treatment": treatment,
            "effect": effect,
            "lift": effect / control if control else None,
            "p_value": p_value,
            "ci_low": max(-1, effect - margin) if infer else None,
            "ci_high": min(1, effect + margin) if infer else None,
            "test": "Exact McNemar",
            "discordant_pairs": discordant,
            "warning": (
                None
                if infer
                else "Too few informative pairs for approximate CI; exact p-value is available."
            ),
        }


class MDECalculator:
    def calculate(self, baseline, n_total, alpha=0.05, power=0.8):
        if not (
            math.isfinite(baseline)
            and 0 < baseline < 1
            and 4 <= n_total <= 10000
            and 0 < alpha < power < 1
        ):
            raise ValueError("Invalid MDE parameters")
        n_b = n_total // 2
        n_a = n_total - n_b
        normal = statistics.NormalDist()
        critical = normal.inv_cdf(1 - alpha / 2)

        def achieved(delta):
            p_b = min(1.0, baseline + delta)
            se = math.sqrt(baseline * (1 - baseline) / n_a + p_b * (1 - p_b) / n_b)
            shift = delta / se
            return normal.cdf(shift - critical) + normal.cdf(-shift - critical)

        low, high = 0.0, 1 - baseline
        result = {
            "n_a": n_a,
            "n_b": n_b,
            "baseline": baseline,
            "alpha": alpha,
            "power": power,
            "mde": None,
            "target_conversion": None,
            "relative_lift": None,
            "warning": None,
        }
        if achieved(high) < power:
            result["warning"] = (
                "Requested power is unattainable for an increase with this sample size."
            )
            return result
        for _ in range(60):
            mid = (low + high) / 2
            if achieved(mid) >= power:
                high = mid
            else:
                low = mid
        p_b = min(1.0, baseline + high)
        result.update(mde=high, target_conversion=p_b, relative_lift=high / baseline)
        if min(n_a * baseline, n_a * (1 - baseline), n_b * p_b, n_b * (1 - p_b)) < 5:
            result["warning"] = (
                "Small expected counts: normal approximation may be unreliable."
            )
        return result


@dataclass
class Experiment:
    name: str
    method: str
    seed: int
    users: tuple[User, ...]
    groups: dict[str, str]
    pairs: dict[str, int] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid4().hex)
    _result: dict | None = field(default=None, repr=False)

    @property
    def status(self):
        return "COMPLETED" if self._result is not None else "RUNNING"

    def complete(self, outcomes, analyzer):
        if self._result is not None:
            raise Conflict("Experiment already completed")
        self._result = analyzer.analyze(
            self.users, self.groups, outcomes, self.method, self.pairs
        )

    def summary(self) -> dict:
        return dict(
            id=self.id,
            name=self.name,
            method=self.method,
            seed=self.seed,
            result=self._result,
            status=self.status,
        )

    def snapshot(self) -> dict:
        return dict(
            self.summary(),
            users=[asdict(user) for user in self.users],
            groups=self.groups,
            pairs=self.pairs,
        )

    @classmethod
    def restore(cls, data: dict):
        return cls(
            id=data["id"],
            name=data["name"],
            method=data["method"],
            seed=data["seed"],
            users=tuple(User(**row) for row in data["users"]),
            groups=data["groups"],
            pairs=data.get("pairs", {}),
            _result=data["result"],
        )

    def allocation_csv(self) -> str:
        stream = io.StringIO()
        writer = csv.writer(stream)
        include_score = all(user.score is not None for user in self.users)
        columns = ["user_id", "segment"]
        if include_score:
            columns.append("score")
        columns.append("group")
        if self.pairs:
            columns.append("pair_id")
        writer.writerow(columns)
        for user in self.users:
            row = [user.user_id, user.segment]
            if include_score:
                row.append(user.score)
            row.append(self.groups[user.user_id])
            if self.pairs:
                row.append(self.pairs[user.user_id])
            writer.writerow(row)
        return stream.getvalue()


class Conflict(ValueError):
    pass
