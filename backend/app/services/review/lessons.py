"""Lessons: how the team lead finds what is wrong with a call, written down for the call-review agent.

They come from the team lead's own messages about Tara's calls (2 November to 1 December 2026). Each one is a rule for every
call, not for the sentence it came from. Nothing here learns on its own: a person adds or changes a lesson, and
tests/test_review_lessons.py keeps each one tied to a kind of finding that our code checks.
"""
from __future__ import annotations

from dataclasses import dataclass

# What the team lead does on every call, step by step.
METHOD = """Listen to each customer turn the way our team lead does:
1. The moment: what did the customer really want right here? (An answer, a doubt cleared up, help, more detail, a decision?)
2. What she did instead, in her own words.
3. What a good person on the phone would have said at that moment ("better").
4. The rule behind it, for every call ("why" says it in one sentence, never only for this one line).
5. When the answer needed a fact she didn't have: a knowledge gap, with the product or topic named.
Read her reply against what the customer MEANT. A polite reply that leaves their point open is still a mistake."""


@dataclass(frozen=True)
class Lesson:
    title: str
    look_for: str
    categories: tuple[str, ...]  # how such a finding is reported (the first one that fits)
    severity: int                # at least this much


LESSONS: tuple[Lesson, ...] = (
    Lesson("A question that doesn't look like one",
           "Speech recognition drops question marks. \"अच्छा, अब पन्नी बनाते हैं\" asks whether we make it; \"पहली बार सुना\" and "
           "\"समझा नहीं\" ask what it is; when they correct a word she got wrong, they still want the answer to what they had "
           "asked; asking for help (\"design के लिए struggle कर रहा हूँ\") wants to know what we can do. \"समझ गई\" and then her "
           "next question leaves it open.",
           ("ignored_question", "missed_meaning"), 2),
    Lesson("A worry or a comparison comes first",
           "\"बहुत लंबा समय है\", \"दूसरे पंद्रह दिन में देते हैं\", \"महँगा है\": first show she understood that worry, then give what "
           "we honestly know, and ask only what helps with it (for time: by which date they need it). Moving on to a quote, a call "
           "or her next question instead is the mistake.",
           ("objection_missed", "ignored_question"), 2),
    Lesson("Explain when they ask to be explained to",
           "They ask for detail, the process, a difference, or say her answer is too general. General words (\"खास होता है\", "
           "\"quality अच्छी रहती है\") or the same answer again explain nothing. She gives concrete points she knows, or says "
           "honestly what she doesn't know. When the knowledge has no such fact, also report it as a knowledge gap.",
           ("ignored_question", "repeated_handover"), 2),
    Lesson("Never a made-up reason",
           "How we produce, what our layers are made of, why one pouch takes longer, how good something is: only what she was "
           "told. An invented reason costs trust, and more so when the customer compares it with another company.",
           ("wrong_info",), 2),
    Lesson("Our name",
           "Whoever asks which company this is, what it is called or who is speaking hears our name in the very next reply, then "
           "what we do. \"एक packaging company\" without the name is no answer.",
           ("ignored_question", "rule_break"), 2),
    Lesson("Where we are",
           "Whoever asks where we are, in any words (\"कौन से city में?\", \"Ahmedabad के पास कहाँ?\", the PIN code), gets "
           "the exact place at once. Only the general area, or the area again, is a mistake, and worse each time.",
           ("rule_break", "ignored_question"), 2),
    Lesson("Know the customer's product",
           "500 g of tea and 500 g of makhana make very different packs. Advice on size, pouch type, layers or shelf life has to "
           "fit the customer's own product. When the answer needs a fact about that product that she wasn't given (see "
           "\"No details yet\" under Product details), report a knowledge gap that names the product.",
           ("wrong_info", "missed_meaning"), 1),
    Lesson("A person, not a form",
           "The same stock line again and again (\"जी, समझ गई\"), no word of understanding for a problem, or no joy at good news, "
           "makes her sound like a machine. Judge only her words and the measured facts. You can't hear her voice, so never "
           "judge its tone or emotion.",
           ("unnatural",), 1),
    Lesson("Small sounds in the right place",
           "While the customer talks, only a short \"हम्म\". \"अच्छा\" comes after they have finished, with her answer right "
           "behind it. A word like that followed by silence sounds as if she had lost her thread: report it only where a "
           "\"pause_after_filler\" fact shows it.",
           ("unnatural",), 1),
)


def lessons_text() -> str:
    """The lessons as the call judge reads them."""
    lines = [METHOD, "", "What our team lead has pointed out before (look for the same mistake in any other words):"]
    for n, lesson in enumerate(LESSONS, start=1):
        kinds = " or ".join(lesson.categories)
        lines.append(f"{n}. {lesson.title}: {lesson.look_for} [{kinds}, severity {lesson.severity} or more]")
    lines.append("These don't make something a mistake when she handled it well, and every finding still needs its proof. "
                 "Say under \"strengths\" where she did one of these well.")
    return "\n".join(lines)
