"""House rules. The assistant gets them with every task, and room answers are checked against them in code."""

import re

import frappe


def active() -> list[dict]:
	fields = ["name", "rule", "when_topic", "when_answer", "then_topic", "then_answer"]
	return frappe.get_all("Estimate Rule", {"disabled": 0}, fields, order_by="creation")


def for_prompt() -> str:
	rules = [" ".join(r.rule.split()) for r in active()]
	if not rules:
		return ""
	return (
		"\n\nThe contractor's own rules. Follow them when they apply, unless the contractor says otherwise for this "
		"job:\n" + "\n".join(f"- {rule}" for rule in rules)
	)


def _words(text) -> list[str]:
	return [w.strip() for w in (text or "").split(",") if w.strip()]


def _has(text: str, words: list[str]) -> bool:
	return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text or "", re.IGNORECASE) for w in words)


def _pairs(answers: list[dict]):
	"""Each checkable rule that applies, with the answers it decides."""
	for rule in active():
		if not (rule.when_topic and rule.when_answer and rule.then_topic and rule.then_answer):
			continue
		why = [
			a for a in answers
			if a["state"] != "na" and _has(a["label"], _words(rule.when_topic)) and _has(a["answer"], _words(rule.when_answer))
		]
		for answer in answers:
			if why and answer["state"] != "na" and _has(answer["label"], _words(rule.then_topic)):
				yield rule, why[0], answer


def apply(answers: list[dict]):
	"""Fill a blank that the rules decide. Two rules that disagree fill nothing."""
	decided = {}
	for rule, _why, answer in _pairs(answers):
		decided.setdefault(answer["id"], set()).add(rule.then_answer)
	for answer in answers:
		if answer["source"] == "rule" and answer["id"] not in decided:
			answer.update(answer="", source="")
		values = decided.get(answer["id"], set())
		if len(values) == 1 and (answer["source"] == "rule" or not (answer["answer"] or answer["state"] or answer["source"] == "typed")):
			answer.update(answer=next(iter(values)), source="rule")
		elif len(values) > 1 and answer["source"] == "rule":
			answer.update(answer="", source="")


def conflicts(answers: list[dict]) -> list[dict]:
	out = []
	for rule, why, answer in _pairs(answers):
		said = answer["answer"]
		if said and not _has(said, [rule.then_answer, "keep", "keep existing"]):
			out.append({"id": answer["id"], "label": answer["label"], "answer": said, "because": why["answer"], "rule": rule.rule})
		elif not said:
			out.append({"id": answer["id"], "label": answer["label"], "answer": "", "because": why["answer"], "rule": rule.rule})
	return out
