"""First words for a message. A person reads, changes and sends it."""
from __future__ import annotations

from typing import Any, Dict


def draft(lead: Dict[str, Any], step: str, company: str, sender: str) -> Dict[str, str]:
    person = lead["name"] if lead["name"] != lead["company_name"] else ""
    product = lead["item_name"] or lead["product_name"]
    en_for, hi_for = (f" for {product}", f" {product} के लिए") if product else ("", "")
    en_hello, hi_hello = f"Hello{' ' + person if person else ''},", f"नमस्ते{' ' + person if person else ''},"
    me_en, me_hi = f"this is {sender} from {company}.", f"मैं {company} से {sender} बोल रहा/रही हूँ।"
    goods_en, goods_hi = product or "our products", product or "हमारे उत्पाद"
    if step in ("sample", "result"):
        en, hi = f"You have our sample{en_for}. How did it do? If anything was not right, please tell me and we will look at it.", f"आपको हमारा सैंपल{hi_for} मिला होगा। कैसा रहा? कुछ ठीक न लगा हो तो ज़रूर बताएँ, हम देखेंगे।"
    elif step in ("quote", "follow", "order") and lead["deal"] and lead["deal"]["quotes"]:
        en, hi = f"I am writing about our quote{en_for}. Is anything still open, such as price, quantity or delivery date?", f"हमारे कोटेशन{hi_for} के बारे में लिख रहा/रही हूँ। दाम, मात्रा या डिलीवरी की तारीख़ के बारे में कुछ पूछना है?"
    elif lead["source"] == "customer":
        en, hi = f"Thank you for your business so far. Was everything fine with the last lot? We would be glad to supply {goods_en} again when you need it.", f"अब तक के सहयोग के लिए धन्यवाद। क्या पिछला माल ठीक था? ज़रूरत हो तो {goods_hi} फिर से भेजने में हमें खुशी होगी।"
    elif lead["source"] == "found":
        en, hi = f"We supply {goods_en}. Does your business buy this, and who should I speak to about it? If it is of no use to you, tell me and I will not write again.", f"हम {goods_hi} सप्लाई करते हैं। क्या आपके यहाँ इसकी ज़रूरत होती है, और इसके लिए किससे बात करूँ? अगर काम का न हो तो बता दें, मैं दोबारा नहीं लिखूँगा/लिखूँगी।"
    else:
        missing = [(e, h) for known, e, h in ((lead["need"], "what will you use it for", "इसका इस्तेमाल किस काम में होगा"), (float(lead["qty"] or 0) > 0, "how much do you need", "कितना चाहिए"), (lead["needed_by"], "by when do you need it", "कब तक चाहिए")) if not known]
        ask_en, ask_hi = ", and ".join(e for e, _ in missing) or "may I call you today", ", और ".join(h for _, h in missing) or "क्या मैं आज आपको फ़ोन कर सकता/सकती हूँ"
        en, hi = f"Thank you for your enquiry{en_for}. To give you the right price and date: {ask_en}?", f"{product + ' के लिए ' if product else ''}आपकी पूछताछ का धन्यवाद। सही दाम और तारीख़ बताने के लिए: {ask_hi}?"
    return {"en": f"{en_hello} {me_en} {en}", "hi": f"{hi_hello} {me_hi} {hi}"}
