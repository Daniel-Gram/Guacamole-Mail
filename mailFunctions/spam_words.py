"""
The word-list part of the spam filter: phrases typical of spam, scam and phishing mail, in English and Danish.

Every rule that matches adds its points to the mail's score (each rule counts once). A mail is spam when the
total reaches the threshold (default 5). Points are chosen so that one ordinary word is never enough on its own:
  4 = almost only seen in scams ("nigerian prince", "toldgebyr")
  3 = strong sign ("you have won", "bekræft dine kortoplysninger")
  2 = suspicious, but appears in real mail too ("click here", "begrænset tid")
  1 = weak sign that only counts together with others ("100% free", "!!!")

The lists are written by hand for this project. The English part is inspired by Apache SpamAssassin's
phrase rules; there is no public Danish list, so the Danish part covers the scams common in Denmark
(parcel fees, MitID, SKAT, banks, prizes).
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    pattern: re.Pattern
    points: float
    label: str  # Shown to the user as the reason, e.g. "Spam words: free money, klik her"


def _rules(*specs):
    return tuple(Rule(re.compile(pattern, re.IGNORECASE), points, label) for pattern, points, label in specs)


# Gap that allows a few words in between ("free unlimited money", "din pakke fra GLS afventer")
_GAP = r"(?:\W+\w+){0,3}\W+"

ENGLISH = _rules(
    # Money, prizes and lotteries
    (rf"\bfree{_GAP}(?:money|cash)\b", 3, "free money"),
    (rf"\bunlimited{_GAP}(?:money|cash|income)\b", 2, "unlimited money"),
    (r"\b(?:you(?:'ve| have)|you are|you're) (?:a )?(?:won|winner|selected)\b", 3, "you have won"),
    (r"\bclaim (?:your|the) (?:prize|reward|money|winnings|gift)\b", 3, "claim your prize"),
    (r"\b(?:lottery|jackpot|sweepstakes?)\b", 2, "lottery"),
    (r"\b(?:inheritance|unclaimed (?:funds?|money|assets?))\b", 3, "inheritance / unclaimed money"),
    (r"\b(?:nigerian? prince|next of kin|beneficiary of)\b", 4, "advance-fee scam"),
    (r"\b(?:wire|bank) transfer of\b", 2, "money transfer"),
    (r"\b(?:make|earn) (?:money|\$?\d[\d,]*) (?:fast|from home|online|per (?:day|week))\b", 3, "make money fast"),
    (r"\bwork from home\b", 1, "work from home"),
    (r"\b(?:double|triple) your (?:money|income|investment)\b", 3, "double your money"),
    (r"\b(?:crypto|bitcoin|forex) (?:investment|opportunity|profits?|trading)\b", 3, "crypto investment"),
    (r"\b(?:risk[- ]free|no risk)\b", 2, "risk-free"),
    (r"\b100% (?:free|guaranteed|satisfied)\b", 2, "100% free/guaranteed"),
    (r"\bmillion (?:dollars|usd|euros?|pounds)\b", 2, "million dollars"),
    # Pressure
    (r"\bact now\b", 2, "act now"),
    (r"\b(?:limited time|offer expires|expires today|last chance|only today)\b", 2, "limited time"),
    (r"\b(?:urgent|immediate) (?:attention|response|action)\b", 2, "urgent action"),
    (r"\bclick (?:here|below|the link|this link)\b", 2, "click here"),
    (r"\b(?:from|via|through|use|open|visit) (?:this|the|my) link\b", 2, "from this link"),
    (r"\b(?:this|it) is (?:definitely |absolutely |really )?not (?:a )?(?:spam|scam)\b", 3, "\"this is not spam\""),
    (r"\bdear (?:friend|customer|user|beneficiary|winner|sir/madam)\b", 2, "dear friend/customer"),
    # Phishing
    (r"\bverify your (?:account|identity|password|payment|card)\b", 3, "verify your account"),
    (r"\b(?:your )?account (?:has been|will be|is) (?:suspended|locked|closed|disabled|limited)\b", 3,
     "account suspended"),
    (r"\b(?:update|confirm) your (?:payment|billing|card|bank) (?:details|information|info)\b", 3,
     "confirm payment details"),
    (r"\bunusual (?:sign-?in )?activity\b.{0,80}\bclick\b", 2, "unusual activity, click"),
    (r"\b(?:your )?(?:package|parcel|delivery) (?:is )?(?:on hold|could not be delivered|awaiting)\b", 3,
     "parcel on hold"),
    (r"\b(?:customs|delivery|shipping) fee\b", 2, "delivery fee"),
    # Classic product spam
    (r"\b(?:viagra|cialis|levitra)\b", 4, "pills"),
    (r"\b(?:male enhancement|weight loss pills?|lose weight fast)\b", 3, "pills / weight loss"),
    (r"\breplica (?:watch(?:es)?|rolex)\b", 3, "replica watches"),
    (r"\b(?:online )?casino\b", 2, "casino"),
    (r"\b(?:cheap|discount) (?:meds|medication|pills|loans?)\b", 3, "cheap pills/loans"),
    (r"\bbad credit\b", 2, "bad credit"),
    (r"\bto be removed from (?:this|our|the) (?:list|mailing)\b", 2, "to be removed from list"),
)

DANISH = _rules(
    # Penge, gevinster og lotteri
    (rf"\bgratis{_GAP}penge\b", 3, "gratis penge"),
    (rf"\buendelig\w*{_GAP}penge\b", 3, "uendelig mange penge"),
    (r"\bdu (?:har|er) (?:vundet|udvalgt|blevet udvalgt|valgt)\b", 3, "du har vundet"),
    (r"\b(?:hent|indløs|modtag|krav) (?:din|dine|jeres) (?:præmie|gevinst|gave|penge|belønning)\b", 3,
     "hent din præmie"),
    (r"\b(?:gratis )?gavekort\b.{0,60}\b(?:vundet|gratis|klik|hent)\b", 2, "gratis gavekort"),
    (r"\b(?:lotteri|jackpot|lodtrækning)\b", 2, "lotteri"),
    (r"\b(?:arv|uafhentede midler|efterladte midler)\b.{0,80}\b(?:overfør|udbetal|kontakt)", 3, "arv / midler"),
    (r"\btjen (?:penge|\d[\d.]*\s*kr\.?) (?:hurtigt|hjemmefra|online|om (?:dagen|ugen))\b", 3, "tjen penge hurtigt"),
    (r"\b(?:fordobl|tredobl) (?:dine|din) (?:penge|indkomst|investering)\b", 3, "fordobl dine penge"),
    (r"\b(?:krypto|bitcoin)\w*\s*(?:investering|gevinst|handel|mulighed)\b", 3, "krypto-investering"),
    (r"\b(?:helt )?uden risiko\b", 2, "uden risiko"),
    (r"\b100 ?% (?:gratis|garanteret)\b", 2, "100% gratis/garanteret"),
    (r"\bmillion(?:er)? (?:kroner|kr|dollars|euro)\b", 2, "millioner kroner"),
    # Pres
    (r"\b(?:handl|svar|reagér|reager) nu\b", 2, "handl nu"),
    (r"\b(?:begrænset tid|kun i dag|sidste chance|tilbuddet udløber|udløber i dag)\b", 2, "begrænset tid"),
    (r"\bklik(?:ker)? (?:her|nedenfor|på (?:linket|dette link|det her link|knappen))\b", 2, "klik her"),
    (r"\b(?:via|fra|gennem|brug|åbn|besøg) (?:(?:dette|det her|mit) link|linket)\b", 2, "via dette link"),
    (r"\b(?:det|dette) er (?:helt |bestemt |altså )?ikke (?:spam|svindel)\b", 3, "\"dette er ikke spam\""),
    (r"\bkære (?:kunde|bruger|ven|vinder|modtager)\b", 2, "kære kunde"),
    # Phishing: banker, MitID, SKAT, pakker
    (r"\bbekræft (?:din|dine|jeres) (?:konto|identitet|adgangskode|kortoplysninger|betalingsoplysninger|oplysninger)\b",
     3, "bekræft dine oplysninger"),
    (r"\b(?:din |jeres )?konto (?:er|bliver|vil blive) (?:spærret|lukket|låst|suspenderet|deaktiveret)\b", 3,
     "konto spærret"),
    (r"\bmitid\b.{0,60}\b(?:udløber|udløbet|spærret|lukket|opdater|forny)", 3, "MitID udløber"),
    (r"\b(?:skat|skattestyrelsen)\b.{0,80}\b(?:tilbagebetaling|refusion|penge tilbage|til gode)\b", 3,
     "SKAT tilbagebetaling"),
    (r"\b(?:din |jeres )?(?:pakke|forsendelse|levering)\b.{0,60}\b(?:afventer|tilbageholdt|kunne ikke leveres|på hold)\b",
     3, "pakke afventer"),
    (r"\b(?:toldgebyr|told(?:afgift)? skal betales|fragtgebyr|leveringsgebyr)\b", 4, "toldgebyr"),
    # Klassisk varespam
    (r"\b(?:potensmidler|vægttabspiller|slankepiller)\b", 3, "piller"),
    (r"\b(?:online ?)?kasino\b", 2, "kasino"),
    (r"\b(?:billige|hurtige) (?:lån|kviklån)\b", 3, "billige lån"),
)

# Signs in how the mail is written, not what it says
_SHORTENER = re.compile(r"\b(?:bit\.ly|tinyurl\.com|t\.co|goo\.gl|is\.gd|ow\.ly|cutt\.ly|rebrand\.ly)/", re.IGNORECASE)
_MONEY = re.compile(r"(?:[$€£]\s?\d{1,3}(?:[.,]\d{3}){1,}|\d{1,3}(?:[.,]\d{3}){2,}\s?(?:kr|kroner|dkk|usd|eur|dollars?))",
                    re.IGNORECASE)
_BANGS = re.compile(r"!{3,}")


def _mostly_capitals(subject: str) -> bool:
    letters = [c for c in subject if c.isalpha()]
    return len(letters) >= 8 and sum(c.isupper() for c in letters) / len(letters) >= 0.7


def score(subject: str, body: str) -> tuple[float, list[str]]:
    """Total spam points for a mail and the labels of the rules that matched (each rule counts once)."""
    subject = subject or ""
    text = f"{subject}\n{body or ''}"
    total, labels = 0.0, []
    for rule in ENGLISH + DANISH:
        if rule.pattern.search(text):
            total += rule.points
            labels.append(rule.label)
    if _mostly_capitals(subject):
        total += 2
        labels.append("subject in CAPITALS")
    if _BANGS.search(text):
        total += 1
        labels.append("!!!")
    if _MONEY.search(text):
        total += 1.5
        labels.append("large money amount")
    if _SHORTENER.search(text):
        total += 2
        labels.append("shortened link")
    return total, labels
