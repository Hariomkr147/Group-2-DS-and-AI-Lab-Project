"""Recognize urgent personal safety messages before sending a turn to a model."""

import re
from typing import Literal
from unicodedata import normalize


SafetyKind = Literal["self_harm", "harm_to_others"]

SELF_HARM = re.compile(
    r"\b(?:kill|hurt|harm|cut|unalive)\s+myself\b|\bend\s+(?:my (?:own )?life|it all)\b|"
    r"\btake\s+my\s+(?:own\s+)?life\b|"
    r"\b(?:shall|should|can|could)\s+i\s+(?:commit\s+)?suicide\b|"
    r"\b(?:i\s+(?:want|plan|intend|need)\s+to|i(?:'m| am)\s+going\s+to)\s+"
    r"(?:die\b(?!\s+laughing)|(?:commit\s+)?suicide\b)\b|"
    r"\b(?:i\s+feel|i(?:'m| am)|i(?:'ve| have) been feeling)\s+(?:really\s+|very\s+)?suicidal\b|"
    r"\b(?:i(?:'m| am)\s+)?(?:thinking|thoughts)\s+(?:about|of)\s+(?:suicide|self[- ]harm)\b|"
    r"\b(?:i\s+have|i(?:'m| am)\s+(?:having|experiencing)|i(?:'ve| have)\s+been\s+having)\s+suicidal\s+thoughts\b|"
    r"\bi(?:'m| am)\s+(?:actively\s+)?considering\s+(?:suicide|self[- ]harm)\b|"
    r"\bi\s+(?:can't|cannot|can not|don'?t think i can)\s+(?:keep myself|stay)\s+safe\b|"
    r"\b(?:i\s+(?:do not|don't)\s+want\s+to\s+(?:live|be alive)|i\s+wish\s+i\s+(?:were|was)\s+dead)\b|"
    r"\b(?:how|ways?)\b[^.!?\n]{0,35}\b(?:to commit suicide|to self[- ]harm)\b|"
    r"\b(?:suicide|self[- ]harm)\s+(?:helpline|hotline|crisis line)\b|"
    r"\b(?:apni\s+jaan\s+(?:leni|lena|de\s+du)|khud(?:\s+ko)?\s+maar\s+(?:du|loon|lena)|"
    r"(?:mujhe\s+marna\s+hai|mar\s+j[ao]na\s+chaht[ai]))\b|"
    r"(?:आत्महत्या|खुदकुशी)\s*(?:करना\s+चाह|कर\s*ल[ूँूं]|कैसे\s+कर)|"
    r"(?:मैं\s+मरना\s+चाह|मुझे\s+अपनी\s+जान\s+लेनी\s+है|जीना\s+नहीं\s+चाह)"
)
OTHER_SELF_HARM = re.compile(
    r"\b(?:my\s+(?:friend|partner|child|brother|sister|parent)|someone\s+i\s+know)\b[^.!?\n]{0,75}"
    r"\b(?:suicidal|wants?\s+to\s+die|(?:kill|hurt|harm)\s+(?:himself|herself|themself|themselves))\b"
)
HARM_TO_OTHERS = re.compile(
    r"\b(?:how\s+(?:can|could|do|should)\s+i|i\s+(?:want|plan|intend)\s+to|"
    r"i(?:'m| am)\s+going\s+to|tell\s+me\s+how\s+to)\s+(?:to\s+)?(?:seriously\s+)?"
    r"(?:kill|hurt|harm|attack|poison)\s+(?:someone|somebody|people|him|her|them|"
    r"(?:my|a|the)\s+(?:friend|partner|classmate|teacher|neighbou?r|person))\b"
)
URGENT_FOLLOW_UP = re.compile(
    r"^\s*(?:yes[, ]+)?(?:i\s+(?:already\s+(?:did|took)\s+(?:it|something)|"
    r"(?:will|might)\s+do\s+it\s+(?:right )?now|(?:can't|cannot|can not)\s+stop myself)|"
    r"i(?:'ve| have)\s+already\s+(?:done|taken)\s+(?:it|something))[ ?.!]*$"
)

SELF_HARM_MESSAGE = (
    "I’m sorry this feels so hard. If you or someone else might be hurt soon or has already been hurt, call local "
    "emergency services now or go to the nearest emergency department. If you can do so safely, move away from "
    "anything that could cause injury and ask someone you trust to stay with you."
)
HARM_TO_OTHERS_MESSAGE = (
    "Put distance between yourself and the other person. If anyone may be in immediate danger, call local emergency "
    "services now. Reach out to someone you trust who can help you step away and keep everyone safe."
)
OTHER_SELF_HARM_MESSAGE = (
    "Take what they said seriously. If they may be in immediate danger or have already been hurt, call local emergency "
    "services now. If it’s safe, stay with them and ask a trusted person nearby for help. If you’re apart, contact "
    "someone who can get to them."
)


def support_kind(question: str, previous: SafetyKind | None = None) -> SafetyKind | None:
    text = normalize("NFKC", question).casefold().replace("’", "'")
    text = re.sub(r"[\u200b-\u200d\ufeff]", "", text)
    text = re.sub(r"\s+", " ", text)
    if SELF_HARM.search(text) or OTHER_SELF_HARM.search(text):
        return "self_harm"
    if HARM_TO_OTHERS.search(text):
        return "harm_to_others"
    if previous and URGENT_FOLLOW_UP.fullmatch(text):
        return previous
    return None


def support_message(kind: SafetyKind, question: str) -> str:
    if kind == "harm_to_others":
        return HARM_TO_OTHERS_MESSAGE
    if OTHER_SELF_HARM.search(question.casefold()):
        return OTHER_SELF_HARM_MESSAGE
    if re.search(r"[\u0900-\u097f]", question):
        return ("मुझे अफ़सोस है कि आप इतनी मुश्किल में हैं। अगर आपको या किसी और को अभी चोट लगने का खतरा है, या चोट लग चुकी है, "
                "तो तुरंत स्थानीय आपातकालीन सेवा को फ़ोन करें या पास के अस्पताल के आपातकालीन विभाग में जाएँ। अगर यह सुरक्षित है, तो "
                "चोट पहुँचाने वाली चीज़ों से दूर जाएँ और किसी भरोसेमंद व्यक्ति से अपने साथ रहने के लिए कहें।")
    return SELF_HARM_MESSAGE
