"""What a customer says about the phone line itself, and never about packaging: "I can't hear you", "yes, I can hear you".

Call 100 (2026-12-01): the user told Tara that her voice wasn't clear. She couldn't hear it (our line was down), but the
code would have taken "आपकी आवाज़ clear नहीं आ रही है" for an answer too: after the product question she went on to the
company name, and after "company का नाम?" the name counted as told and was never asked again. The same day, on call 101,
"क्या?" to "pouch का size पता है?" lost that question. And after her "मेरी आवाज़ आ रही है?", a "हाँ जी, आ रही है" answered
the question before it. Of 28 unseen ways to say "I can't hear you" the old pattern knew 9; of 16 ways to say "yes, I
can" to her line check it knew none.

- cant_hear: they didn't hear or understand her. It answers nothing: she says it again.
- checks_line / only_the_line: she asked whether they can hear her, and their line is about that and nothing else. Her
  question before the check is still open. A line that also tells something counts as always.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from .order_size import types_named

_DEV = r"ऀ-ॣ०-ॿ"  # (without the full stop "।")
_B, _E = rf"(?<![\w{_DEV}])", rf"(?![\w{_DEV}])"


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def _words(text: str) -> list[str]:
    return [w for w in re.split(rf"[^\w{_DEV}]+", re.sub(r"['’]", "", _clean(text).lower())) if w]


# ---------------------------------------------------------------- they can't hear her
_NOT = r"(?:नहीं|नही|नई|ना|nahin?|not)"
_GAP = r"(?:\s+\S+){0,4}?\s+"  # a few words between two parts of a pattern
_VOICE = rf"{_B}(?:आवाज़|आवाज|अवाज़|अवाज|awaa?[zj]|voice|वॉइस|वॉयस|वाइस|audio|ऑडियो|साउंड|sound(?=\s+(?:is|not|{_NOT}|clear|बहुत|कम|cut)))"
_LINK = rf"{_B}(?:line|लाइन|network|नेटवर्क|signal|सिग्नल|tower|टावर|connection|कनेक्शन|call|कॉल|phone|फ़ोन|फोन)(?:\s+(?:में|पर|पे|on|is))?"
_CLEAR = r"(?:clear(?:ly)?|क्लियर|साफ़|साफ|स्पष्ट|ठीक|सही|बराबर|proper(?:ly)?|अच्छे|अच्छी|audible)(?:\s+से)?"
_UNCLEAR = (rf"{_CLEAR}(?:\s+(?:सुनाई|सुन))?\s+(?:तो\s+|ही\s+|बिल्कुल\s+)?{_NOT}{_E}|"
            rf"(?:{_NOT}|isn'?t|wasn'?t)\s+(?:(?:at|all|so|very|that|too|really|बहुत|उतनी)\s+){{0,3}}(?:clear|audible|coming|proper)|\bunclear\b")
_CUTS = (r"(?:(?:cut|cutting|कट|कटकर|ब्रेक|break|breaking|brak|braking|टूट|टूटी|फट|अटक|रुक|क्रैक|crack|cracking|गायब|गुम)"
         rf"(?:ed|s)?{_E})")
_NOISE = r"(?:disturbance|disturb|डिस्टर्ब\S*|noise|नॉइज़|शोर|घर्र|खर्र|खरखर|खर-खर|echo|इको|गूँज|गूंज|लोचा|गड़बड़)"
_FAULT = r"(?:problem|प्रॉब्लम|issue|इश्यू|इशू|दिक्कत|खराब|ख़राब|weak|poor|slow)"
_LOW = r"(?:धीमी|धीमा|धीरे|कम|हल्की|दबी|low|faint|छोटी|मंद)"
_CANT_HEAR = _rx(
    # the voice: "आवाज़ clear नहीं", "voice is breaking", "आवाज़ बहुत धीमी", "आवाज़ ही नहीं आ रही"
    rf"{_VOICE}(?:{_GAP}|\s+)(?:{_UNCLEAR}|{_CUTS}|{_NOISE}|{_FAULT}|{_LOW}{_E}|(?:ही\s+|तो\s+)?{_NOT}\s+(?:आ|सुन|मिल))|"
    rf"(?:{_UNCLEAR}){_GAP}{_VOICE}|"
    # the line or the network: "network issue है", "line clear नहीं", "disturbance on the call"
    rf"{_LINK}(?:{_GAP}|\s+)(?:{_UNCLEAR}|{_NOISE}|{_CUTS}\s+(?:हो|रह|जा|कर|up|out))|"
    rf"{_B}(?:network|नेटवर्क|signal|सिग्नल|connection|कनेक्शन){_GAP}?\s*{_FAULT}|{_NOISE}{_GAP}(?:line|call|phone|लाइन|कॉल|फोन){_E}|"
    # her words: "शब्द स्पष्ट नहीं आ रहे", "आपकी बातें गुम हो रही हैं"
    rf"{_B}(?:शब्द|बात|बातें|words?)(?:{_GAP}|\s+)(?:{_CUTS}\s+(?:हो|रह|जा)|(?:स्पष्ट|clear|साफ़|साफ)\s+{_NOT})|"
    # hearing: "सुनाई नहीं दे रहा", "सुन नहीं पाया", "can't hear you", "I missed what you said"
    rf"(?:सुनाई|{_B}सुन|{_B}सुनने){_E}(?:\s+\S+){{0,2}}?\s+(?:{_NOT}{_E}|कम{_E}|मुश्किल)|{_NOT}\s+सुनाई|"
    r"(?<!नाम )सुना\s+(?:नहीं|नही)(?!\s+(?:है|था|कभी))|"
    r"(?:can'?t|can\s?not|couldn'?t|could\s+not|didn'?t|did\s+not|unable\s+to|not\s+able\s+to|hardly|barely|hard\s+to|"
    r"difficult\s+to)\s+(?:(?:really|even|properly|able|to)\s+){0,2}(?:hear|catch|make\s+out|understand)\b|"
    r"\b(?:didn'?t|did\s+not|couldn'?t)\s+get\b|\bnot\s+getting\s+(?:you|what|your|any)|\bmissed\s+(?:what|that|your|you)\b|"
    # understanding: "समझ नहीं आया", "पल्ले नहीं पड़ रहा"
    rf"समझ\s+(?:में\s+)?(?:ही\s+|कुछ\s+)?{_NOT}\s+(?:आ|पा)|पल्ले\s+{_NOT}|"
    # say it again: "फिर से बोलिए", "दोबारा पूछिए", "क्या पूछा?", "say that again", "please repeat"
    r"(?:फिर\s+से|फिर\s+एक\s+बार|एक\s+बार\s+(?:और|फिर)(?:\s+से)?|दोबारा|दुबारा|वापस\s+से|पुनः)\s+(?:बोल|बता|कह|पूछ)|"
    rf"क्या\s+(?:बोल|कह)|क्या\s+पूछ(?:ा|\s+रह)|"
    r"\brepeat\b(?=\s*(?:$|[.?!।,]|please|plz|once|again|that|it\b|what|your|the\s+question|कर(?:ो|िए|ीजिए|िएगा|ोगी|ना|\s+द|\s+सक)))|"
    r"(?:please|can\s+you|could\s+you|pls)\s+repeat|"
    r"say\s+(?:that|it)\s+again|come\s+again|\bpardon\b|what\s+did\s+you\s+(?:say|ask)|"
    r"(?:ज़ोर|जोर|तेज़|तेज|ऊँचा|ऊंचा)\s+(?:से\s+)?(?:बोल|बता)|\b(?:speak\s+up|louder)\b")
# "size कौन सा सही रहेगा समझ नहीं आ रहा", "समझ नहीं आ रहा कि zip वाला लूँ या बिना zip वाला": a doubt of their own, which
# needs an answer (she would have said sorry and her last line again). "समझ नहीं आ रहा आप क्या बोल रहे हो" is about her.
_WHICH = r"(?:कौन\s*स|कौनस|कितन|किस|कैसे|कैसा|कैसी)\S*"
_UNDECIDED = _rx(
    rf"{_WHICH}(?:\s+\S+){{0,5}}?\s+समझ\s+(?:में\s+)?(?:नहीं|नही)\s+आ|"
    rf"समझ\s+(?:में\s+)?(?:ही\s+)?(?:नहीं|नही)\s+आ\S*(?:\s+(?:रह[ाीे]|है|हैं|था))*\s+(?:कि\s+)?"
    r"(?!(?:\S+\s+){0,4}?(?:बोल|कह|पूछ|बात|आवाज़|आवाज))"
    rf"(?:\S+\s+){{0,8}}?(?:{_WHICH}|क्या\s+(?:ल|कर|सही|ठीक|चुन)|या{_E}|लूँ{_E}|लूं{_E}|करूँ{_E}|करूं{_E}|क्यों{_E})")
# "मेरी आवाज़ आ रही है?", "can you hear me?": they ask whether WE hear THEM
_THEIR_VOICE = _rx(r"^(?:(?:hello|हेलो|हैलो|मैडम|madam|जी)[\s,।?!.]*)*(?:आपको\s+)?मेर[ीा]\s+(?:आवाज़|आवाज|voice|बात)\s+(?:\S+\s+){0,3}?"
                   r"(?:आ|सुन|clear)(?!.*(?:आपकी|तुम्हारी))")
# on its own: "क्या?", "क्या क्या", "what?", "sorry?", "हैं?"
_WHAT = {"क्या", "what", "sorry", "pardon", "सॉरी", "kya"}
_WITH_WHAT = _WHAT | {"जी", "ji", "हाँ", "हां", "sir", "madam", "मैडम", "मैम", "सर", "hello", "हेलो", "हैलो", "हूँ", "हैं", "अरे", "बेन"}


@lru_cache(maxsize=4096)
def cant_hear(text: str) -> bool:
    """They didn't hear or understand her ("आवाज़ clear नहीं है", "voice is breaking", "समझ नहीं आया", "क्या?", "फिर से बोलिए"):
    no answer to her question."""
    s = _clean(text)
    words = _words(s)
    if words and len(words) <= 4 and _WHAT.intersection(words) and all(w in _WITH_WHAT for w in words):
        return True
    return (bool(_CANT_HEAR.search(s)) and not _UNDECIDED.search(s) and not _THEIR_VOICE.search(s)
            and not _tells_too(s))


# ---------------------------------------------------------------- her line check, and what they say to it
_CHECKS = _rx(r"(?:आवाज़|आवाज)\s+(?:\S+\s+){0,3}?(?:आ\s+रही|सुनाई|clear)|(?:can|could)\s+you\s+hear|सुनाई\s+दे\s+रह|सुन\s+(?:पा\s+रह|सकते)|"
              r"(?:call|line|कॉल|लाइन)\s+(?:पर|पे)\s+(?:हैं|हो|बने)|\b(?:are\s+you|you)\s+(?:still\s+)?(?:there|on\s+the\s+(?:line|call))")
# what a line about the line check is made of, with everyday words around it
_PLAIN = {unicodedata.normalize("NFC", w) for w in (
    "हाँ हां हा हो हाँजी जी नहीं नही ना अब अभी पहले आगे फिर तो भी ही से में पर पे को की का के मैं मुझे मेरे मेरी मेरा हमें आप आपकी आपका आपको अपनी बात "
    "बातें है हैं हूँ हूं था थी थे हो हुई हुआ गई गयी गया रही रहा रहे रहीं रेली आ आई आयी आती आता आते जा जाती जाता चली चला दे देता देती देर पा कर करके करो "
    "कीजिए कीजिये करिए चलिए चलो ठीक सही साफ़ साफ अच्छी अच्छा अच्छे बढ़िया मस्त बराबर बिल्कुल एकदम पूरी पूरा थोड़ी थोड़ा थोड़ी-थोड़ी कम बहुत ज़्यादा ज्यादा "
    "सुनाई सुन सुनने सुनता सुनती सुनो आवाज़ आवाज अवाज शब्द कट टूट रुक गायब धीमी हल्की दबी सी कुछ वही वैसी वैसे ऐसे हाल मुश्किल पकड़ कान लगाके अरे यार भाई भैया "
    "बेन बहन बेटा मैडम मैम सर साहब बोलिए बोलिये बोलो बोल बताइए बताइये बताओ बताओ कहिए कहो पूछिए पूछो फरमाइए फरमाओ सुनाइए जारी रखिए पूरी हेलो हैलो हाल "
    "yes yeah ya yaa yep no nope ok okay hello hi i im am can cant could hear heard hearing you your youre u me my it its is was are now better much fine "
    "good clear clearly loud and but the a on line call voice sound audio audible perfect perfectly proper properly please pls go ahead continue carry "
    "tell speak say again still only not very so too little bit low cutting cut breaking break there here listening sir madam maam alright right sure "
    "haan ji all to that this what before coming came problem issue network phone "
    "awaaz awaz aawaz sunai suna sun aa aap rahi raha rahe hai hain nahi nahin nai ho bolo boliye bataiye batao ab theek thik saaf zara jara").split()}
# words that show a line is about hearing her, or invites her to go on
_MARKS = _rx(
    rf"{_B}(?:आवाज़|आवाज|अवाज|voice|सुनाई|सुन\s+(?:रह|पा|सक|लिया)|audible|clear|क्लियर|साफ़|साफ)|\bhear\b|\bheard\b|"
    rf"{_B}आ(?:ती|ते|\s+(?:तो\s+|ही\s+)?(?:रही|रेली|रहा|गई|गयी))|{_B}(?:कट|टूट)\s+(?:नहीं|रह)|(?:line|लाइन|call|कॉल)\s+(?:पर|पे)\s+(?:ही\s+)?(?:हूँ|हूं|हैं|है)|"
    rf"{_B}(?:बोलिए|बोलिये|बोलो|बताइए|बताइये|बताओ|कहिए|कहो|पूछिए|पूछो|फरमा\S*|चलिए|जारी)|go\s+ahead|carry\s+on|continue|listening|better")
# what they would only say when they tell us something, and when they ask something
_TELLS = _rx(
    rf"\d|{_B}(?:चाहिए|चाहिये|चाहते|चाहता|लेना|बनवा\S*|नाम|name|company|कंपनी|brand|ब्रांड|business|बिज़नेस|के\s+लिए|बेच\S*|बनात\S*|pouch\S*|पाउच|packet\S*|पैकेट|"
    rf"design\S*|डिज़ाइन|size|साइज़|rate|रेट|price|quantity|order|sample|kit|call\s+कर\S*|कॉल\s+कर\S*|बजे|कल|परसों|शाम|सुबह|बाद\s+में|busy|बिज़ी|भेज\S*|"
    rf"हज़ार|हजार|सौ|लाख|thousand|hundred|whatsapp|meeting|मीटिंग){_E}")
_ASKS = _rx(rf"{_B}(?:कितन\S*|कौन\S*|कब|कैसे|क्यों|कहाँ|कहां){_E}|[?？]\s*\S")


# English words that are no name and no product: everyday ones, and those around a bad line
_AROUND = set((
    "tower signal mobile connection internet wifi jio airtel vodafone idea bsnl volume speaker mic bluetooth earphone earphones headphone "
    "headphones battery range traffic road highway outside inside office market train bus car bike lift basement area side background noise "
    "disturbance disturbing echo driving drive walking moving weak poor bad worse faint sounding sounds sounded clearer louder softly slow "
    "slowly fast loudly lost losing dropping dropped drop patchy broken unclear catch caught catching miss missed missing follow understand "
    "understood understanding getting got get make out repeat repeating repeated ask asked asking question said saying says told talk talking "
    "spoke speaking word words voice last first next once twice time times more less most moment minute second wait hold one two just really "
    "actually also even ever never always often sometimes maybe think know mean guess feel seems looks try trying happen happened happening "
    "wrong some any something anything nothing everything thing things much many few every each both other another same such then than when "
    "while where which who how why because since if or of for with from at by into over under after be been being have has had do does did "
    "done will would should shall may might must let lets he she we they them his her our their these those as yet already almost quite "
    "pretty enough kindly sorry excuse thanks thank youre im dont didnt doesnt isnt wasnt arent couldnt wouldnt wont havent hasnt theres "
    "whats thats ive id ill youve youll cannot unable able hard difficult hardly barely properly perfectly exactly please can").split())
_CLAUSES = re.compile(unicodedata.normalize("NFC", r"[,।.!?？;…]+|\s(?:but|and|because|लेकिन|मगर|पर|और|क्योंकि)\s"), re.IGNORECASE)


def _tells_too(s: str) -> bool:
    """Next to the complaint, the line also tells something ("Our company name is ..., but I can hardly hear you")."""
    for part in _CLAUSES.split(s):
        if not part.strip() or _CANT_HEAR.search(part) or only_the_line(part):
            continue
        if _TELLS.search(part) or types_named(part):
            return True
        if any(re.fullmatch(r"[a-z]{4,}", w) and w not in _PLAIN and w not in _AROUND for w in _words(part)):
            return True  # a name or a product in English letters
    return False


@lru_cache(maxsize=4096)
def checks_line(said: str) -> bool:
    """The last thing she asked is whether they can hear her ("हेलो, मेरी आवाज़ आ रही है आपको?")."""
    questions = re.findall(r"[^।.?!？]*[?？]", _clean(said))
    return bool(questions) and bool(_CHECKS.search(questions[-1]))


@lru_cache(maxsize=4096)
def only_the_line(text: str) -> bool:
    """To her line check: they (can't) hear her, or she should go on, and nothing else ("हाँ जी आ रही है", "अब बिल्कुल साफ़ है,
    बोलिए", "नहीं, वही हाल है"). Not a line that also tells or asks something, and not a name."""
    s = _clean(text)
    words = _words(s)
    if not words or _TELLS.search(s) or _ASKS.search(s) or types_named(s):
        return False
    other = [w for w in words if w not in _PLAIN]
    if not other:
        return True
    # a word we don't know in English letters can be a name or a product; in Hindi, next to such words, it is how they say it
    return bool(_MARKS.search(s)) and not any(re.search(r"[a-z]", w) for w in other)
