"""Whether a first-answer model answers on this computer as it did where its answers were measured.

Processors round differently, and a calibrated threshold allows for that (`calibration.DRIFT`). The allowance
was measured on the processor libraries of the pinned llama.cpp release at hand, not on every one it brings.
The runtime therefore asks each first-answer model these synthetic questions once before its first use, and a
computer on which an answer differs by more adopts nothing.
"""
from http.client import HTTPConnection
import json
import math

SECONDS = 60


def _question(state, instructions, **criteria):
    return {"state": state, "questions": {"choice": {"type": "choice", "instructions": instructions,
                                                     "criteria": criteria}}}


QUESTIONS = ()
# By the weights' SHA-256: the option and confidence of each question.
EXPECTED = {}


def log_odds(confidence):
    confidence = min(max(confidence, 1e-6), 1 - 1e-6)
    return math.log(confidence / (1 - confidence))


def holds(port, weights, limit):
    """Raises on a failed request or an ill-formed reply. Weights without expected answers never hold."""
    expected = EXPECTED.get(weights)
    if expected is None:
        return False
    for question, (choice, confidence) in zip(QUESTIONS, expected, strict=True):
        answer = _ask(port, question)
        if answer["choice"] != choice or abs(log_odds(answer["confidence"]) - log_odds(confidence)) > limit:
            return False
    return True


def _ask(port, question):
    connection = HTTPConnection("127.0.0.1", port, timeout=SECONDS)
    try:
        connection.request("POST", "/v1/systemone", body=json.dumps(question, ensure_ascii=False).encode(),
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        answer = json.loads(response.read(65536))["answers"]["choice"]
        if response.status != 200 or type(answer["choice"]) is not str or type(answer["confidence"]) not in (int, float):
            raise ValueError
        return answer
    except (KeyError, TypeError):
        raise ValueError("ill-formed answer") from None
    finally:
        connection.close()
