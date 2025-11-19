"""
Comprehensive Blackbox payload validator for GENERATE and EDIT modes.

Public API:
  validate_payload(payload: dict) -> (bool, None|str)

The validator enforces:
 - Allowed CSE topics: "ada", "python", "web_development"
 - GENERATE mode required fields and types
 - EDIT mode requires both source_package and edit_request
 - Question schema validation for MCQ and coding types

This module is intentionally defensive and returns precise error messages
to help callers fix payloads before runtime.
"""
from typing import Any, Dict, List, Tuple
import re

ALLOWED_TOPICS = {"ada", "python", "web_development"}
ALLOWED_MODES = {"single", "multiplayer"}
ALLOWED_FORMATS = {"mcq", "coding", "mixed"}
ALLOWED_DIFFICULTIES = {"easy", "medium", "hard", "mixed"}
ALLOWED_EDIT_ACTIONS = {
    "add", "remove", "replace", "modify", "shuffle",
    "adjust_scoring", "adjust_difficulty", "adjust_topic",
    "regenerate_tests", "rewrite_explanations", "sanitize"
}


def _is_nonempty_str(x: Any) -> bool:
    return isinstance(x, str) and len(x.strip()) > 0


def _word_count_leq(s: str, limit: int) -> bool:
    return len(re.findall(r"\w+", s)) <= limit


def _validate_mcq_payload(payload: Dict, require_hidden: bool = True) -> Tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "MCQ payload must be an object."

    prompt = payload.get("prompt")
    options = payload.get("options")
    option_ids = payload.get("option_ids")

    if not _is_nonempty_str(prompt):
        return False, "MCQ payload missing 'prompt' or it's empty."
    if not isinstance(options, list) or not (3 <= len(options) <= 5):
        return False, "MCQ 'options' must be a list with 3 to 5 items."
    for opt in options:
        if not _is_nonempty_str(opt):
            return False, "Each MCQ option must be a non-empty string."
    if not isinstance(option_ids, list) or len(option_ids) != len(options):
        return False, "MCQ 'option_ids' must be a list matching length of 'options'."

    if require_hidden:
        hidden = payload.get("hidden_answer") or {}
        correct = hidden.get("correct_option_id")
        explanation = hidden.get("explanation")
        if correct not in option_ids:
            return False, "MCQ hidden_answer.correct_option_id must be one of option_ids."
        if not _is_nonempty_str(explanation) or not _word_count_leq(explanation, 120):
            return False, "MCQ hidden_answer.explanation must be <=120 words and non-empty."

    return True, ""


def _validate_coding_payload(payload: Dict, require_hidden: bool = True) -> Tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "Coding payload must be an object."

    required_fields = [
        "description", "input_description", "output_description",
        "constraints", "sample_tests", "allowed_languages"
    ]
    for f in required_fields:
        if f not in payload:
            return False, f"Coding payload missing required field: {f}."

    if not _is_nonempty_str(payload.get("description")):
        return False, "Coding 'description' must be a non-empty string."
    if not isinstance(payload.get("sample_tests"), list) or len(payload.get("sample_tests")) < 1:
        return False, "Coding 'sample_tests' must be a non-empty list."
    for t in payload.get("sample_tests"):
        if not isinstance(t, dict) or "input" not in t or "expected_output" not in t:
            return False, "Each sample test must be an object with 'input' and 'expected_output'."

    allowed = payload.get("allowed_languages")
    if not isinstance(allowed, list) or not set(["python", "ada", "javascript"]).issubset(set(allowed)):
        # Require at least python, ada, javascript to be present per spec
        return False, "Coding 'allowed_languages' must include at least 'python','ada','javascript'."

    if require_hidden:
        hidden = payload.get("hidden_answer") or {}
        if not isinstance(hidden, dict):
            return False, "Coding 'hidden_answer' must be present and an object."
        if not _is_nonempty_str(hidden.get("reference_solution_notes")):
            return False, "Coding hidden_answer.reference_solution_notes must be a non-empty string."
        canonical = hidden.get("canonical_tests")
        hidden_tests = hidden.get("hidden_tests")
        if not isinstance(canonical, list) or len(canonical) < 2:
            return False, "Coding hidden_answer.canonical_tests must be a list with at least 2 tests."
        if not isinstance(hidden_tests, list) or len(hidden_tests) < 3:
            return False, "Coding hidden_answer.hidden_tests must be a list with at least 3 tests."
        for t in canonical + hidden_tests:
            if not isinstance(t, dict) or "input" not in t or "expected_output" not in t:
                return False, "All canonical and hidden tests must include 'input' and 'expected_output'."

    return True, ""


def _validate_question_schema(q: Dict, require_hidden: bool = True) -> Tuple[bool, str]:
    if not isinstance(q, dict):
        return False, "Each question must be an object."
    q_id = q.get("q_id")
    if not _is_nonempty_str(q_id):
        return False, "Question missing 'q_id' or it is empty."
    q_type = q.get("type")
    if q_type not in {"mcq", "coding"}:
        return False, "Question 'type' must be 'mcq' or 'coding'."
    topic = q.get("topic")
    if not _is_nonempty_str(topic) or topic.lower() not in ALLOWED_TOPICS:
        return False, f"Question 'topic' must be one of {sorted(ALLOWED_TOPICS)}."
    difficulty = q.get("difficulty")
    if difficulty not in {"easy", "medium", "hard"}:
        return False, "Question 'difficulty' must be 'easy','medium' or 'hard'."
    tlim = q.get("time_limit_seconds")
    if not isinstance(tlim, int) or tlim <= 0:
        return False, "Question 'time_limit_seconds' must be a positive integer."

    payload = q.get("payload")
    if not isinstance(payload, dict):
        return False, "Question 'payload' must be an object."

    if q_type == "mcq":
        # MCQ expects hidden_answer inside top-level question per earlier schemas
        # Some packages place hidden_answer alongside payload, so check both
        hidden = q.get("hidden_answer") or payload.get("hidden_answer")
        if hidden:
            payload_with_hidden = dict(payload)
            payload_with_hidden["hidden_answer"] = hidden
            ok, msg = _validate_mcq_payload(payload_with_hidden, require_hidden=True)
            if not ok:
                return False, msg
        else:
            # If no hidden provided but require_hidden, error
            if require_hidden:
                return False, "MCQ question must include 'hidden_answer' with correct_option_id and explanation."
            ok, msg = _validate_mcq_payload(payload, require_hidden=False)
            if not ok:
                return False, msg

    else:  # coding
        # Hidden tests may live in q['hidden_answer'] or payload['hidden_answer']
        hidden = q.get("hidden_answer") or payload.get("hidden_answer")
        payload_with_hidden = dict(payload)
        payload_with_hidden["hidden_answer"] = hidden
        ok, msg = _validate_coding_payload(payload_with_hidden, require_hidden=require_hidden)
        if not ok:
            return False, msg

    # reveal_after_submission boolean
    ras = q.get("reveal_after_submission")
    if not isinstance(ras, bool):
        return False, "Question 'reveal_after_submission' must be a boolean."

    return True, ""


def validate_payload(payload: Dict) -> Tuple[bool, str]:
    """Top-level validation.

    Returns (True, None) on success, otherwise (False, error_message).
    """
    if not isinstance(payload, dict):
        return False, "Payload must be a JSON object."

    # EDIT MODE
    if "source_package" in payload or "edit_request" in payload:
        if "source_package" not in payload or "edit_request" not in payload:
            return False, "EDIT MODE ERROR: Both 'source_package' and 'edit_request' must be present."
        if not isinstance(payload["source_package"], dict):
            return False, "'source_package' must be an object."
        if not isinstance(payload["edit_request"], dict):
            return False, "'edit_request' must be an object."

        edit = payload["edit_request"]
        action = edit.get("action")
        if not _is_nonempty_str(action) or action not in ALLOWED_EDIT_ACTIONS:
            return False, f"Invalid edit action: {action}."

        targets = edit.get("targets")
        if targets is not None and not (targets == "all" or isinstance(targets, list)):
            return False, "'targets' must be a list of q_id strings or the string 'all'."

        # If source_package contains questions, validate them
        sp = payload["source_package"]
        questions = sp.get("questions")
        if questions is not None:
            if not isinstance(questions, list):
                return False, "source_package.questions must be a list."
            for q in questions:
                ok, msg = _validate_question_schema(q, require_hidden=True)
                if not ok:
                    return False, f"Invalid question '{q.get('q_id','<unknown>')}': {msg}"

        return True, None

    # GENERATE MODE
    required = ["mode", "session_id", "num_questions"]
    if any(k in payload for k in required):
        for k in required:
            if k not in payload:
                return False, f"GENERATE MODE ERROR: Missing required field '{k}'."

        mode = payload.get("mode")
        if mode not in ALLOWED_MODES:
            return False, "Field 'mode' must be either 'single' or 'multiplayer'."

        if not _is_nonempty_str(payload.get("session_id")):
            return False, "'session_id' must be a non-empty string."

        if not isinstance(payload.get("num_questions"), int) or payload.get("num_questions") < 1:
            return False, "'num_questions' must be an integer >= 1."

        topics = payload.get("topics", [])
        if not isinstance(topics, list):
            return False, "'topics' must be an array (possibly empty)."
        for t in topics:
            if not isinstance(t, str):
                return False, "Each topic must be a string."
            if t and t.lower() not in ALLOWED_TOPICS:
                return False, f"Invalid topic: {t}. Allowed: {sorted(list(ALLOWED_TOPICS))}."

        difficulty = payload.get("difficulty", "mixed")
        if difficulty not in ALLOWED_DIFFICULTIES:
            return False, "Invalid difficulty. Allowed: easy, medium, hard, mixed."

        fmt = payload.get("format", "mcq")
        if fmt not in ALLOWED_FORMATS:
            return False, "Invalid format. Allowed: mcq, coding, mixed."

        mix = payload.get("mix", {"mcq_percent": 80, "coding_percent": 20})
        if not isinstance(mix, dict):
            return False, "'mix' must be an object with mcq_percent and coding_percent."
        mcq_p = mix.get("mcq_percent")
        coding_p = mix.get("coding_percent")
        if not isinstance(mcq_p, (int, float)) or not isinstance(coding_p, (int, float)):
            return False, "Mix percentages must be numeric."
        if int(mcq_p + coding_p) != 100:
            return False, "Mix percentages must add up to 100."

        tps = payload.get("time_per_question_seconds")
        if tps is not None and (not isinstance(tps, int) or tps <= 0):
            return False, "'time_per_question_seconds' must be a positive integer if provided."

        seed = payload.get("seed")
        if seed is not None and not isinstance(seed, int):
            return False, "'seed' must be an integer when provided."

        if mode == "multiplayer":
            players = payload.get("players")
            if not isinstance(players, list) or len(players) < 2:
                return False, "Multiplayer mode requires a 'players' array with at least two players."

        return True, None

    return False, "Missing payload: provide GENERATE or EDIT fields."
