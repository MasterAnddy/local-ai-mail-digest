from __future__ import annotations

import json
import logging
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from classifier import EmailClassifier
from config import AccountConfig
from models import EmailMessage
from storage import Storage

LOGGER = logging.getLogger(__name__)

LEVELS: tuple[str, ...] = ("P1", "P2", "P3")
RISKS: tuple[str, ...] = ("low", "medium", "high")


@dataclass(slots=True)
class LabelSample:
    """One labelled email ready to be replayed through the classifier."""

    email_id: int
    account_id: int
    subject: str
    sender_email: str
    truth_level: str
    truth_phishing: str
    recorded_level: str | None
    recorded_phishing: str | None
    message: EmailMessage
    label_kind: str = "correction"


@dataclass(slots=True)
class Prediction:
    email_id: int
    subject: str
    sender_email: str
    truth_level: str
    truth_phishing: str
    recorded_level: str | None
    recorded_phishing: str | None
    predicted_level: str
    predicted_phishing: str
    predicted_score: int
    predicted_tags: list[str]
    predicted_reason: str
    rule_hit_count: int
    top_rule_hits: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "email_id": self.email_id,
            "subject": self.subject,
            "sender_email": self.sender_email,
            "truth_level": self.truth_level,
            "truth_phishing": self.truth_phishing,
            "recorded_level": self.recorded_level,
            "recorded_phishing": self.recorded_phishing,
            "predicted_level": self.predicted_level,
            "predicted_phishing": self.predicted_phishing,
            "predicted_score": self.predicted_score,
            "predicted_tags": list(self.predicted_tags),
            "predicted_reason": self.predicted_reason,
            "rule_hit_count": self.rule_hit_count,
            "top_rule_hits": list(self.top_rule_hits),
        }


class ConfusionMatrix:
    """Small dependency-free confusion matrix with per-label metrics."""

    def __init__(self, labels: Sequence[str]) -> None:
        self.labels = tuple(labels)
        self.counts: dict[tuple[str, str], int] = {
            (truth, predicted): 0 for truth in self.labels for predicted in self.labels
        }
        self.unknown = 0

    def add(self, truth: str | None, predicted: str | None) -> None:
        if truth not in self.labels or predicted not in self.labels:
            self.unknown += 1
            return
        self.counts[(truth, predicted)] += 1

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    @property
    def correct(self) -> int:
        return sum(self.counts[(label, label)] for label in self.labels)

    @property
    def accuracy(self) -> float | None:
        if not self.total:
            return None
        return self.correct / self.total

    def support(self, label: str) -> int:
        return sum(self.counts[(label, predicted)] for predicted in self.labels)

    def predicted_count(self, label: str) -> int:
        return sum(self.counts[(truth, label)] for truth in self.labels)

    def precision(self, label: str) -> float | None:
        denominator = self.predicted_count(label)
        if not denominator:
            return None
        return self.counts[(label, label)] / denominator

    def recall(self, label: str) -> float | None:
        denominator = self.support(label)
        if not denominator:
            return None
        return self.counts[(label, label)] / denominator

    def f1(self, label: str) -> float | None:
        precision = self.precision(label)
        recall = self.recall(label)
        if precision is None or recall is None or (precision + recall) == 0:
            return None
        return 2 * precision * recall / (precision + recall)

    def to_dict(self) -> dict[str, Any]:
        return {
            "labels": list(self.labels),
            "total": self.total,
            "correct": self.correct,
            "accuracy": self.accuracy,
            "unknown": self.unknown,
            "matrix": {
                truth: {predicted: self.counts[(truth, predicted)] for predicted in self.labels}
                for truth in self.labels
            },
            "per_label": {
                label: {
                    "support": self.support(label),
                    "predicted": self.predicted_count(label),
                    "precision": self.precision(label),
                    "recall": self.recall(label),
                    "f1": self.f1(label),
                }
                for label in self.labels
            },
        }


class Evaluator:
    """Replays labelled emails through the current classifier and scores it.

    Two label sets, deliberately kept apart:

    * corrections - strong labels. The human explicitly changed the verdict, so
      the corrected value is ground truth. This set is biased by construction:
      it only contains mail the system got wrong or the user cared enough to
      touch. Accuracy here is NOT the system's accuracy on the whole inbox.
    * accepted - weak labels. Classified a while ago and never corrected. Used
      only to detect regressions, never to claim accuracy.
    """

    def __init__(self, storage: Storage, classifier: EmailClassifier, use_model: bool = False) -> None:
        self.storage = storage
        self.classifier = classifier
        self.use_model = use_model
        self._accounts: dict[int, AccountConfig] = storage.account_map()

    # ------------------------------------------------------------------ load

    def _build_sample(self, row: dict[str, Any], label_kind: str) -> LabelSample | None:
        account = self._accounts.get(int(row["account_id"]))
        if account is None:
            LOGGER.debug("跳过 email_id=%s：找不到对应账户 %s", row["email_id"], row["account_id"])
            return None
        try:
            metadata = json.loads(row["metadata_json"])
            message = EmailMessage.from_metadata(metadata)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("跳过 email_id=%s：无法还原邮件内容 (%s)", row["email_id"], exc)
            return None
        truth_level = row.get("truth_level")
        if truth_level not in LEVELS:
            return None
        return LabelSample(
            email_id=int(row["email_id"]),
            account_id=int(row["account_id"]),
            subject=row.get("subject") or "",
            sender_email=row.get("sender_email") or "",
            truth_level=truth_level,
            truth_phishing=row.get("truth_phishing") or "low",
            recorded_level=row.get("recorded_level"),
            recorded_phishing=row.get("recorded_phishing"),
            message=message,
            label_kind=label_kind,
        )

    def load_correction_samples(
        self, days: int | None = None, limit: int | None = None
    ) -> tuple[list[LabelSample], int]:
        rows = self.storage.list_correction_labels(days=days, limit=limit)
        samples = [self._build_sample(row, "correction") for row in rows]
        kept = [item for item in samples if item is not None]
        return kept, len(rows) - len(kept)

    def load_accepted_samples(
        self, min_age_days: int = 3, limit: int = 500
    ) -> tuple[list[LabelSample], int]:
        rows = self.storage.list_accepted_labels(min_age_days=min_age_days, limit=limit)
        samples = [self._build_sample(row, "accepted") for row in rows]
        kept = [item for item in samples if item is not None]
        return kept, len(rows) - len(kept)

    # ----------------------------------------------------------------- score

    def predict(self, sample: LabelSample) -> Prediction:
        account = self._accounts[sample.account_id]
        if self.use_model:
            result = self.classifier.classify(sample.message, account)
        else:
            result = self.classifier.classify_rules_only(sample.message, account)
        ordered_hits = sorted(result.rule_hits, key=lambda hit: abs(hit.weight), reverse=True)
        return Prediction(
            email_id=sample.email_id,
            subject=sample.subject,
            sender_email=sample.sender_email,
            truth_level=sample.truth_level,
            truth_phishing=sample.truth_phishing,
            recorded_level=sample.recorded_level,
            recorded_phishing=sample.recorded_phishing,
            predicted_level=result.importance_level,
            predicted_phishing=result.phishing_risk,
            predicted_score=result.score,
            predicted_tags=list(result.category_tags),
            predicted_reason=result.reason,
            rule_hit_count=len(result.rule_hits),
            top_rule_hits=[f"{hit.hit_value}({hit.weight:+g})" for hit in ordered_hits[:5]],
        )

    def _score_predictions(self, predictions: Iterable[Prediction]) -> dict[str, Any]:
        replay_level = ConfusionMatrix(LEVELS)
        recorded_level = ConfusionMatrix(LEVELS)
        replay_phishing = ConfusionMatrix(RISKS)
        recorded_phishing = ConfusionMatrix(RISKS)

        fixed: list[Prediction] = []
        still_wrong: list[Prediction] = []
        newly_wrong: list[Prediction] = []

        for prediction in predictions:
            replay_level.add(prediction.truth_level, prediction.predicted_level)
            replay_phishing.add(prediction.truth_phishing, prediction.predicted_phishing)
            if prediction.recorded_level is not None:
                recorded_level.add(prediction.truth_level, prediction.recorded_level)
            if prediction.recorded_phishing is not None:
                recorded_phishing.add(prediction.truth_phishing, prediction.recorded_phishing)

            was_right = prediction.recorded_level == prediction.truth_level
            is_right = prediction.predicted_level == prediction.truth_level
            if is_right and not was_right:
                fixed.append(prediction)
            elif not is_right and not was_right:
                still_wrong.append(prediction)
            elif not is_right and was_right:
                newly_wrong.append(prediction)

        return {
            "level": {"replay": replay_level, "recorded": recorded_level},
            "phishing": {"replay": replay_phishing, "recorded": recorded_phishing},
            "fixed": fixed,
            "still_wrong": still_wrong,
            "newly_wrong": newly_wrong,
        }

    def evaluate(
        self,
        days: int | None = None,
        limit: int | None = None,
        include_accepted: bool = True,
        accepted_limit: int = 300,
        accepted_min_age_days: int = 3,
    ) -> dict[str, Any]:
        correction_samples, correction_skipped = self.load_correction_samples(days=days, limit=limit)
        correction_predictions = [self.predict(sample) for sample in correction_samples]
        scored = self._score_predictions(correction_predictions)

        accepted_block: dict[str, Any] | None = None
        if include_accepted:
            accepted_samples, accepted_skipped = self.load_accepted_samples(
                min_age_days=accepted_min_age_days, limit=accepted_limit
            )
            accepted_predictions = [self.predict(sample) for sample in accepted_samples]
            matrix = ConfusionMatrix(LEVELS)
            flips: list[Prediction] = []
            for prediction in accepted_predictions:
                matrix.add(prediction.truth_level, prediction.predicted_level)
                if prediction.predicted_level != prediction.truth_level:
                    flips.append(prediction)
            accepted_block = {
                "sample_size": len(accepted_samples),
                "skipped": accepted_skipped,
                "min_age_days": accepted_min_age_days,
                "matrix": matrix,
                "flips": flips,
            }

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "rules+model" if self.use_model else "rules-only",
            "window_days": days,
            "corrections": {
                "sample_size": len(correction_samples),
                "skipped": correction_skipped,
                **scored,
            },
            "accepted": accepted_block,
            "distribution": self.storage.classification_distribution(),
        }


# --------------------------------------------------------------- formatting


def _pct(value: float | None) -> str:
    return "  n/a " if value is None else f"{value * 100:5.1f}%"


def _display_width(text: str) -> int:
    """Terminal column count, counting CJK glyphs as two columns."""
    return sum(2 if unicodedata.east_asian_width(char) in ("W", "F") else 1 for char in text)


def _ljust(text: str, width: int) -> str:
    return text + " " * max(0, width - _display_width(text))


def _rjust(text: str, width: int) -> str:
    return " " * max(0, width - _display_width(text)) + text


def _render_matrix(matrix: ConfusionMatrix, title: str) -> list[str]:
    lines = [title]
    if not matrix.total:
        lines.append("  (没有样本)")
        return lines
    width = max(6, max(_display_width(label) for label in matrix.labels)) + 3
    label_column = max(12, _display_width("  真实\\预测") + 2)
    header = _ljust("  真实\\预测", label_column)
    header += "".join(_rjust(label, width) for label in matrix.labels)
    lines.append(header + "  |" + _rjust("合计", 8) + _rjust("recall", 9))
    for truth in matrix.labels:
        row = _ljust("  " + truth, label_column)
        row += "".join(_rjust(str(matrix.counts[(truth, predicted)]), width) for predicted in matrix.labels)
        row += "  |" + _rjust(str(matrix.support(truth)), 8) + _rjust(_pct(matrix.recall(truth)), 9)
        lines.append(row)
    precision_row = _ljust("  precision", label_column)
    precision_row += "".join(_rjust(_pct(matrix.precision(label)), width) for label in matrix.labels)
    lines.append(precision_row)
    lines.append(f"  accuracy = {_pct(matrix.accuracy)}  ({matrix.correct}/{matrix.total})")
    if matrix.unknown:
        lines.append(f"  (另有 {matrix.unknown} 条标签不在 {matrix.labels} 之内，已忽略)")
    return lines


def _render_examples(title: str, predictions: Sequence[Prediction], limit: int) -> list[str]:
    if not predictions:
        return []
    lines = ["", f"{title}（显示前 {min(limit, len(predictions))} / {len(predictions)} 条）"]
    for prediction in predictions[:limit]:
        subject = prediction.subject.replace("\n", " ")[:58]
        lines.append(
            f"  #{prediction.email_id} 应为 {prediction.truth_level} / 实际 {prediction.predicted_level}"
            f" (score={prediction.predicted_score})"
        )
        lines.append(f"      主题: {subject}")
        lines.append(f"      发件: {prediction.sender_email}")
        if prediction.top_rule_hits:
            lines.append(
                f"      主要命中({prediction.rule_hit_count}条): {', '.join(prediction.top_rule_hits)}"
            )
    return lines


def format_report_text(report: dict[str, Any], example_limit: int = 8) -> str:
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append("邮件分类评估报告")
    lines.append("=" * 72)
    lines.append(f"生成时间: {report['generated_at']}")
    lines.append(f"评估模式: {report['mode']}")
    lines.append(f"时间窗口: {report['window_days'] or '不限'} 天")

    distribution = report.get("distribution") or {}
    levels = distribution.get("levels") or {}
    if levels:
        total = sum(levels.values())
        parts = [f"{label}={levels.get(label, 0)}({levels.get(label, 0) / total * 100:.0f}%)" for label in LEVELS]
        lines.append(f"当前全库分级分布: {'  '.join(parts)}  合计 {total}")
    risks = distribution.get("phishing_risks") or {}
    if risks:
        total_risk = sum(risks.values())
        parts = [f"{label}={risks.get(label, 0)}({risks.get(label, 0) / total_risk * 100:.0f}%)" for label in RISKS]
        lines.append(f"当前全库钓鱼风险分布: {'  '.join(parts)}")

    corrections = report["corrections"]
    lines.append("")
    lines.append("-" * 72)
    lines.append(
        f"[强标注] 人工修正过的邮件  样本 {corrections['sample_size']} 条"
        f"（跳过 {corrections['skipped']} 条无法还原）"
    )
    lines.append("-" * 72)
    lines.append("注意：这批样本是你亲手改过的，本身就偏向系统判错的那一部分。")
    lines.append("      这里的准确率不代表系统在整个收件箱上的准确率，只能用来比较改动前后。")

    if corrections["sample_size"]:
        lines.append("")
        lines.extend(_render_matrix(corrections["level"]["recorded"], "[改动前] 当时系统的输出 vs 你的修正"))
        lines.append("")
        lines.extend(_render_matrix(corrections["level"]["replay"], "[改动后] 当前规则重放结果 vs 你的修正"))
        lines.append("")
        lines.append(
            f"修好: {len(corrections['fixed'])} 条   仍然判错: {len(corrections['still_wrong'])} 条"
            f"   新判错: {len(corrections['newly_wrong'])} 条"
        )
        lines.append("")
        lines.extend(_render_matrix(corrections["phishing"]["replay"], "[改动后] 钓鱼风险重放结果 vs 你的修正"))
        lines.extend(_render_examples("仍然判错的样本", corrections["still_wrong"], example_limit))
        lines.extend(_render_examples("被本次改动改坏的样本", corrections["newly_wrong"], example_limit))
    else:
        lines.append("")
        lines.append("  还没有任何人工修正记录。先到 Web 面板改几封判错的邮件，这里才会有数据。")

    accepted = report.get("accepted")
    if accepted:
        lines.append("")
        lines.append("-" * 72)
        lines.append(
            f"[弱标注] 分类后 {accepted['min_age_days']} 天以上、你没有修正过的邮件"
            f"  样本 {accepted['sample_size']} 条"
        )
        lines.append("-" * 72)
        lines.append("注意：这批不是真值，只是「你当时没有反对」。用途只有一个——检测回归。")
        matrix: ConfusionMatrix = accepted["matrix"]
        lines.append("")
        lines.append(f"  与历史结论一致率 = {_pct(matrix.accuracy)}  ({matrix.correct}/{matrix.total})")
        lines.append(f"  被本次规则改动翻转 = {len(accepted['flips'])} 条")
        lines.extend(_render_examples("翻转样本", accepted["flips"], example_limit))

    lines.append("")
    return "\n".join(lines)


def report_to_json(report: dict[str, Any]) -> dict[str, Any]:
    corrections = report["corrections"]
    payload: dict[str, Any] = {
        "generated_at": report["generated_at"],
        "mode": report["mode"],
        "window_days": report["window_days"],
        "distribution": report["distribution"],
        "corrections": {
            "sample_size": corrections["sample_size"],
            "skipped": corrections["skipped"],
            "level_recorded": corrections["level"]["recorded"].to_dict(),
            "level_replay": corrections["level"]["replay"].to_dict(),
            "phishing_recorded": corrections["phishing"]["recorded"].to_dict(),
            "phishing_replay": corrections["phishing"]["replay"].to_dict(),
            "fixed": [item.to_dict() for item in corrections["fixed"]],
            "still_wrong": [item.to_dict() for item in corrections["still_wrong"]],
            "newly_wrong": [item.to_dict() for item in corrections["newly_wrong"]],
        },
    }
    accepted = report.get("accepted")
    if accepted:
        payload["accepted"] = {
            "sample_size": accepted["sample_size"],
            "skipped": accepted["skipped"],
            "min_age_days": accepted["min_age_days"],
            "matrix": accepted["matrix"].to_dict(),
            "flips": [item.to_dict() for item in accepted["flips"]],
        }
    return payload
