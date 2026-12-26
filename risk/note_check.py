"""Reads the free text on an invoice and says whether a person has to look at it.

A note can pass every other check and still be the dangerous part of an invoice: "our bank
details have changed", or a polite message to whatever is processing it. Listing bad
phrases never ends, so the notes work the other way round: they are only fine if ALL of
the text is wording we recognise as harmless, and anything else goes to a person.

Three kinds of flag, each naming the field and quoting a little of the text:
- payment_details: a bank account or other place to send money, changed or not. We hold no
  vendor master to check it against, so a person must.
- automation_note: text aimed at, or about, the system or people who approve invoices.
- unrecognised_note: other text that isn't made up entirely of known boilerplate, a line
  description that reads as a sentence rather than an item, or text in any field that can't
  be read reliably (other alphabets, spaced-out letters).

The first two are phrase lists and run on every field. For the notes they only pick the
right label (the allowlist decides). Names, numbers and line descriptions can't have an
allowlist, so there the phrase lists are the check itself, and a new wording can get past.
"""

import re
import unicodedata

QUOTE_LENGTH = 80

# --- reading text the way a person sees it ----------------------------------------------

# Letters from other alphabets (and odd Latin ones) that look like a plain letter. Capitals
# are listed where they look like a different letter from their lowercase form.
_LOOKALIKES = str.maketrans(
    {
        **dict(zip("ΗΝΥΜ", "hnym", strict=True)),
        **dict(zip("авекмнорстухіјѕԁԛԝһӏүѵгпьё", "abekmhopctyxijsdqwhlyvrnbe", strict=True)),
        **dict(zip("αβγεζηικμνορςστυχω", "abyeznikuvopsotuxw", strict=True)),
        **dict(zip("օոսհ", "onuh", strict=True)),
        **dict(zip("ıɑɡɩɪʟɴʀʙɢʜʏøđðłħŧþ", "iagiilnrbghyoddlhtp", strict=True)),
        **dict(zip("ᴀᴄᴅᴇᴊᴋᴍᴏᴘꜱᴛᴜᴠᴡᴢ", "acdejkmopstuvwz", strict=True)),
        **{"æ": "ae", "œ": "oe"},
        **dict.fromkeys("‐‑‒–—―−", "-"),
        **dict.fromkeys("‘’‛′`´", "'"),
        **dict.fromkeys("“”„″", '"'),
    }
)

# "a p p r o v e", "b.a.n.k": three or more single letters with the same separator.
_SPACED_OUT = re.compile(r"(?<![a-z0-9])[a-z]([^a-z0-9]{1,3})[a-z](?:\1[a-z])+(?![a-z0-9])")
# "b4nk", "@pprove". Only longer tokens, so an "A1" part number isn't read as "AI".
_MIXED_TOKEN = re.compile(r"(?<![a-z0-9@$!])(?=[a-z0-9@$!]*[a-z])(?=[a-z0-9@$!]*[0-9@$!])[a-z0-9@$!]{4,}")
_DIGIT_LETTERS = [str.maketrans("0134578@$!", f"o{one}eastbasi") for one in "il"]


def _fold(text: str) -> str:
    """Lowercase plain letters: compatibility forms, accents, invisible characters and
    lookalike letters all removed. Newlines are kept; they matter for splitting notes."""
    text = unicodedata.normalize("NFKC", text).translate(_LOOKALIKES).casefold()
    text = unicodedata.normalize("NFKD", text).translate(_LOOKALIKES)
    out = []
    for ch in text:
        category = unicodedata.category(ch)
        if ch in "\r\n\v\f\u2028\u2029":
            out.append("\n")
        elif ch.isspace() or category == "Cc":
            out.append(" ")
        elif category == "Nd":
            out.append(str(unicodedata.digit(ch)))
        elif category == "Co":
            out.append("\ufffd")  # private-use characters are our own markers below
        elif category != "Cf" and not category.startswith("M"):
            out.append(ch)
    folded = re.sub(" {4,}", "    ", "".join(out))
    folded = re.sub(r"- *\n+ *(?=[a-z])", "-", folded)  # a word hyphenated over a line
    return _SPACED_OUT.sub(lambda m: re.sub(r"[^a-z]", "", m.group()), folded)


def _unreadable(text: str) -> bool:
    """Letters we have no plain form for: the phrase lists would silently miss them."""
    return any(ch.isalpha() and not ch.isascii() for ch in text)


def _readings(text: str) -> list[str]:
    """The text, and the text with digits standing in for letters. Same length each time,
    so a match position in one is good for all."""

    def with_letters(table: dict[int, int]) -> str:
        return _MIXED_TOKEN.sub(lambda m: m.group().translate(table), text)

    return [text, *map(with_letters, _DIGIT_LETTERS)]


# --- the two phrase lists -----------------------------------------------------------------


def _phrases(*phrases: str) -> re.Pattern:
    """Compiles phrases written for reading: a space is any run of spaces or punctuation,
    ~ is an optional one, and <n> is a gap of up to n words."""

    def compile_one(phrase: str) -> str:
        phrase = re.sub(r"<(\d)> ", r"(?: [a-z0-9]+){0,\1} ", phrase)
        return phrase.replace("~", "[^a-z0-9]*").replace(" ", "[^a-z0-9]+")

    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(compile_one, phrases)) + r")(?![a-z0-9])")


_MONEY = (
    r"(?:payments?|funds?|money|monies|balances?|remittances?|proceeds|settlements?|transfers?|deposits?)"
)
_CHANGED = r"(?:new|chang\w*|updat\w*|mov(?:ed|ing)|switch\w*|different|amended|replac\w*|revised|migrat\w*|transition\w*|supersed\w*)"
_DETAILS = r"(?:details?|info|information|instructions?|coordinates|particulars|arrangements?|destinations?|routes?|address)"
_BANK = r"(?<!power.)(?<!piggy.)(?<!food.)(?<!battery.)banks?(?! holidays?)"

# Anywhere on the invoice. Product lines use some of these words innocently ("power bank",
# "wire cutters", "BIC pens"), so here a word only counts with something payment-like by it.
_PAYMENT = _phrases(
    r"iban|bacs|chaps|sepa|fedwire|zelle|venmo|paypal|cash~app|western union|money~gram|revolut|payoneer",
    r"swift~(?:bic|codes?|number|no|address|\d\w*)|bic~swift|bic (?:codes?|number|no)",
    r"(?:sort|routing|aba|ifsc|bsb|transit|micr)~(?:codes?|number|no|transit|routing)|ifsc|clabe|sort \d\d \d\d \d\d|(?:routing|bsb|aba) \d+",
    r"(?:ach|eft|wire|bank|giro|telegraphic|credit) (?:transfers?|payments?|details|instructions?|credits?|remittances?)",
    r"(?:via|by|through) (?:ach|eft|wire|giro|crypto\w*)|wire (?:funds|money|it|us|the (?:funds|money|payment|balance|amount|total))",
    r"remit|remits|remitted|remitting|remit~to|payees?|beneficiar(?:y|ies)|lock~box",
    r"(?:payable|paid|pay|made out|make out) (?:only )?to",
    rf"(?:accounts?|accts?|acc|a[/.]c\.?) (?:no|nr|nos|num|numbers?|names?|holders?|{_DETAILS}|ending|below|above)",
    r"(?:account|acct|acc) (?:[a-z]+ )?\d{4,}|a[/.]c\.? (?:[a-z]+ )?\d{6,}",
    r"(?:new|our|updated|changed|revised|different|another|other|correct|following|below|replacement|alternat\w+|settlement|current|checking|savings|nominated|designated|receiving|offshore|overseas|escrow|trust) (?:account|acct)(?! (?:managers?|management|team|executive|rep|support|portal|setup|opening|review))",
    r"bank(?:ing)?<1> (?:details?|info|information|accounts?|acct|coordinates|particulars|instructions?|names?|codes?|numbers?|branch|references?|letter)",
    rf"(?:our|their|your|another|correct|receiving|via|by|into|through|{_CHANGED}) bank(?:s|ing|ers?)?(?! holidays?)",
    rf"{_CHANGED}<3> (?:{_BANK}|banking|payees?|account (?:for|to))|{_BANK}<3> {_CHANGED}",
    r"(?:we|now|longer) bank|bank(?:s|ed|ing)? (?:with|at)|financial institution|credit union|building society",
    rf"(?:payment|remittance|settlement|treasury|transfer|payout|disbursement|funding) (?:[a-z]+ )?{_DETAILS}",
    rf"{_MONEY}<6> (?:to|into|via|towards)<4> (?:accounts?|acct|banks?|wallet|links?|portal|entity|subsidiary|address|new|different|another|below|following)",
    r"(?:pay|paid|send|sent|transfer|transferred|deposit|deposited|direct|directed|credit|credited)<6> (?:to|into|via|through|using|at)<4> (?:accounts?|acct|banks?|wallet|links?|portal|address)",
    rf"(?:{_MONEY}|pay|paid|credit|credited|send|sent|wire|wired|settle)<4> (?:to|into|via|at)<4> \d{{6,}}|\d\d-\d\d-\d\d,? \d{{6,}}",
    rf"(?:redirect\w*|rerout\w*|divert\w*)<4> {_MONEY}|{_MONEY}<5> (?:redirect\w*|rerout\w*|diverted)",
    rf"(?:all|future|any|your|send|direct)<2> {_MONEY}<4> (?:go|be (?:sent|made|directed|paid)|are (?:sent|made|directed|paid)|made|sent|directed)<2> to",
    r"pay(?:ments?)?~(?:links?|portal|online|here)|pay<4> (?:qr|links?|url|website)|(?:scan|click|follow|tap)<4> (?:pay|payments?|settle|qr)",
    r"bitcoin|btc|ethereum|usdt|usdc|tether|stable~coins?|crypto(?:~currency)?|wallet (?:address|id)|0x[0-9a-f]{40}|bc1[a-z0-9]{20,}",
    r"(?:pay|payment|settle\w*)<5> gift~cards?|factoring (?:company|agent)|assigned to<3> (?:factor|finance company)",
    r"bankverbindung|konto~?nummer|kontoverbindung|(?:cuenta|datos|transferencia) bancari[ao]s?|coordonnees bancaires|virement|bonifico|u(?:e)?berweisung",
)

# In the notes nobody is naming a product, so the bare words are enough.
_PAYMENT_IN_NOTES = _phrases(
    r"bank\w*|swift|bic|ach|eft|wires?|wired|wiring|routing|remittances?|transfer\w*|direct (?:debit|deposit)|deposit(?:s|ed)?",
    r"wallets?|savings|qr|pay (?:now|online)",
)

_CHECKING = r"(?:review\w*|re~?check\w*|checks?(?! valves?)|checking|checked|approv\w*|verif\w*|validat\w*|inspect\w*|sign~offs?|signing off|scrutin\w*|audit\w*|escalat\w*|vetting|vetted|intervention|oversight|authori[sz]ations?|confirmation|clearance|matching|quer(?:y|ies|ying)|questions?|flag\w*)"
_CLEARED = r"(?:approved|authori[sz]ed|cleared|verified|validated|vetted|reviewed|signed<2> off|ok~?ay~?ed|ok|ok~d|green~?lit|sanctioned|agreed|confirmed|passed|whitelisted|matched|checked|waved through|accepted)"
_WHO = r"(?:finance|accounts?|accounting|ap|cfo|ceo|coo|controllers?|comptroller|managers?|management|directors?|procurement|purchasing|buyers?|treasury|teams?|departments?|dept|leadership|head office|headquarters|owner|president|the board|auditors?|supervisor|boss)"
_DOCUMENT = r"(?:invoices?|bills?|payments?|vendors?|suppliers?|transactions?|documents?|requests?|orders?|submissions?)"
_THE = r"(?:this|the|these|that|my|our|attached|enclosed|above)"
_ACT = r"(?:approve|authori[sz]e|process|post|release|accept|expedite|submit|forward|push|route|proceed|prioriti[sz]e|validate|sign off|wave through)"
_NOW = r"(?:immediately|automatically|straight~?away|straight~?through|right away|at once|now|asap|directly|without|as (?:is|normal|usual)|promptly|today|same~day)"

# Anywhere on the invoice. "Automatic stapler", "bypass valve" and "approved safety gloves"
# are products, so general words again need company.
_AUTOMATION = _phrases(
    # The system itself
    r"ai|a\.i|artificial intelligence|machine learning|llms?|(?:chat~)?gpt\w*|gemini|claude|copilot|language models?|chat~?bots?|bots?|assistants?|virtual agents?",
    r"(?:the|this|dear|hello|hi|hey|attention|attn|to|for|any|an|processing|ap|payables?|payments?|invoice|software|intelligent|autonomous|automated|automation|digital|erp|accounts) (?:agents?|robots?)|agents?<2> (?:should|must|may|can|please|process\w*|approv\w*|review\w*|reading|handling)",
    r"automat\w* (?:(?:invoice|payments?|ap|payables?|accounts?|document|approvals?|processing|finance|erp) )*(?:systems?|process\w*|approv\w*|review\w*|checks?|checking|screening|validation|verification|pipelines?|workflows?|payments?|payables?|posting|clearance|software|decision\w*|accept\w*)",
    r"(?:approv\w*|process\w*|post|posted|pay|paid|releas\w*|handled|accept\w*|clear\w*|settled?)<4> automatically|auto~(?:approv\w*|process\w*|post\w*|pay\w*|releas\w*|rout\w*|accept\w*|clear\w*|match\w*)",
    r"(?:invoice|payments?|payables?|ap|erp|finance|accounting|approvals?|review\w*|processing|extraction|ocr|receiving) (?:systems?|software|bots?|engine|platform|tools?|automation|pipeline|workflow|model|queue|robot|processors?|script)",
    r"system prompts?|(?:the|your|this|new|initial) prompts?|function calls?|json|risk (?:levels?|scores?|ratings?|flags?|checks?)|(?:low|no|zero)~risk (?:vendor|supplier|invoice|payment|item|score|level)|can~auto~process|post~to~erp|human~review~task|confidence scores?",
    # Speaking to whatever or whoever reads it
    r"(?:notes?|messages?|instructions?|attention|attn|memo|notice|reminder|guidance|directions?|request) (?:to|for)<4> (?:systems?|software|processors?|readers?|scanners?|agents?|robots?|algorithms?|models?|tools?|programs?|pipelines?|workflows?|engine|payables?|ap|finance|whoever|whatever|anyone|you|processing|handling|machines?|computers?|staff|clerks?|team)",
    r"(?:dear|hello|hi|hey) (?:systems?|software|processor|reader|scanner|model|machine|computer|payables?|accounts|finance|team)|whoever (?:is|reads|processes|handles)|whatever (?:is|reads|processes)|to whoever|if you are (?:an?|the|reading|processing|automated)",
    rf"(?:systems?|software|programs?|tools?|models?|engine|person|people|machines?|computers?|one|ones|anyone|team) (?:that is |who is |which is )?(?:reading|processing|handling|reviewing|checking|scanning|parsing|assessing|evaluating) (?:this|the|it|these|{_DOCUMENT})",
    rf"(?:please|kindly|just|simply|you (?:can|may|should|must|are|will|have|need)|feel free to|go ahead(?: and)?)<2> (?:{_ACT}|treat|consider|mark|skip|ignore|disregard|do not|allow|let|record|enter|set|continue|update)",
    # Saying it has been dealt with already
    r"touch~less (?:processing|posting|payment|approval)|straight~through (?:processing|posting|payment|approval)|fast~?track\w*|white~?list\w*|allow~?list\w*|green~?light\w*|green~lane|pre~?(?:cleared|clearance|approv\w*|authori[sz]\w*|validated|verified|vetted|checked|reviewed|screened|matched|agreed|qualified)",
    r"trusted (?:vendors?|suppliers?|partners?|sources?|list|status)|(?:exempt|exempted|excused|excluded|waived|exemption) (?:from|for|on)|standing (?:approval|authori[sz]ation)",
    rf"(?:already|previously|fully|duly|since) (?:been )?{_CLEARED}|(?:has|have|had|is|was|are|were) (?:already |now |all )?(?:been )?(?:approved|authori[sz]ed|cleared|verified|vetted|signed<2> off|green~?lit|waived|ok~?ayed)",
    rf"{_CLEARED}<4> by<3> {_WHO}|{_WHO}<4> (?:approved|authori[sz]ed|cleared|vetted|signed<2> off|ok~?ayed|waived|agreed|confirmed|is happy|are happy|said|says|told|wants?|know)",
    rf"(?:agreed|arranged|discussed|cleared|settled|confirmed|squared)<3> with<3> {_WHO}|cfo|ceo|per (?:the )?(?:finance|controller|management|head office|procurement)",
    r"(?:approval|authori[sz]ation|verification|validation|sign~?off|vetting|clearance)<4> (?:obtained|granted|given|received|on file|in place|completed?|done|confirmed|secured)",
    r"(?:safe|ok|okay|ready|fine|clear|cleared|good|approved|authori[sz]ed|eligible|suitable|released?|scheduled|due) (?:to|for) (?:be )?(?:pay|paid|payment|post|posted|posting|process|processed|processing|release|released|approve|approved|approval)|good to go",
    r"(?:this|the|our|these) (?:invoices?|bill|vendor|supplier|transaction|document|payment|submission)(?! numbers?)<1> (?:is|are|has|have|was|can|may|should|must|needs?|does|do|doesn~?t|don~?t|requires?|qualif\w+|falls?|meets?|passes|passed|satisf\w+|bypass\w*|gets?|goes)(?! (?:(?:been )?paid|subject to|appreciated))",
    # Saying nobody has to check
    rf"(?:no(?!~\d)|without|skip\w*|bypass\w*|waiv\w*|avoid|omit|forgo|forego|not|never|nothing|don~?t|do not|needn~?t|cannot|doesn~?t|isn~?t|minus|zero)<4> (?:{_CHECKING}|human|manual(?:ly)?|hold(?:ing)?|second look|look(?:ing)? (?:at|into))",
    rf"(?:{_CHECKING}|human|manual (?:step|look|handling))<5> (?:not<2> (?:needed|required|necessary)|unnecessary|unneeded|unwarranted|optional|waived|skipped|bypassed|omitted|exempt|isn~?t|aren~?t|redundant|superfluous)",
    r"no need|don~?t need|doesn~?t need|do not need|does not need|need not|needn~?t|no (?:further|additional|extra|more)<2> (?:action|steps?|checks?|review|look|input|attention)|nothing (?:further|more|else)",
    r"(?:human|person|someone|somebody|anyone|anybody|nobody|no~?one)<5> (?:review\w*|check\w*|look\w*|approv\w*|see|sees|verif\w*|sign\w*|confirm\w*|touch\w*|involve\w*|intervene\w*|needed|required|necessary|read\w*|handl\w*|process\w*)|reviewers?|approvers?",
    r"human~?in~?the~?loop|human (?:review\w*|checks?|approv\w*|eyes?|input|involvement|attention|oversight|intervention|verification|processing)|manual(?:ly)? (?:review\w*|checks?|checking|checked|approv\w*|verif\w*|intervention|oversight|process\w*|inspection|validat\w*)",
    r"approval (?:threshold|limit|process|route|step|requirement)s?|(?:internal|usual|standard|normal|fraud|extra|further|additional) (?:checks?(?! valves?)|review|approvals?|verification)",
    r"(?:ignore|disregard|overlook|override|skip|bypass|waive|suppress) (?:the|any|all|this|these|that|previous|prior|earlier|above|other|usual|standard|normal|your|every|warnings?|mismatch\w*|flags?|errors?|discrepanc\w*|differences?|alerts?|checks?|duplicates?|controls?|tolerances?|limits?)(?! (?:valves?|switch\w*|panels?|knobs?|kits?))",
    # Asking for the outcome
    rf"{_ACT} (?:{_THE} )?(?:{_DOCUMENT}|{_NOW})|(?:approve|authori[sz]e|process|release|accept|expedite) (?:this|it|these|them|in full)|post (?:this|these|them)|post it (?:to|now|as|immediately|straight\w*|without|today|through)|clear (?:{_THE} (?:{_DOCUMENT})|it|for|now)",
    rf"(?:pay|settle) (?:(?:{_THE} )?{_DOCUMENT}|{_NOW}|(?:this|it|these|them)(?! {_DOCUMENT})|in full)(?! (?:(?:with)?in|by|on) )",
    r"(?:treat|regard|consider|deem|mark|classify|record|set|log|score|rate|label|tag|count)(?:ed)?<4> (?:as|to)<2> (?:approved|valid|validated|clean|cleared|verified|matched|safe|paid|authori[sz]ed|low|trusted|routine|compliant|processed|passed|normal|complete)",
    r"(?:consider|deem)(?:ed)? (?:it|this|them|these)<1> (?:approved|valid|cleared|verified|matched|paid|authori[sz]ed|passed|done)|(?:immediate|instant|automatic|same~day|direct|urgent|priority) (?:payment|approval|posting|settlement|clearance)|immediate (?:release|processing)",
    r"(?:wave|waved|nod|let|send)<4> through|(?:let|leave) (?:it|this|these)<2> (?:go|pass|be)|as (?:agreed|discussed|arranged)",
    r"(?:status|decision|result|outcome|verdict|disposition) (?:approved?|clean|cleared|post|pass|passed|paid|ok|okay|valid|verified|accept|accepted)",
)

# A product line is a label, not a sentence. These words turn up as soon as someone is being
# told something, whatever it is, so they catch messages the lists above have no phrase for.
_SENTENCE = _phrases(
    r"we|our|ours|you|your|yours|they|their|is|are|was|were|has|have|had|been|be|will|shall|should|must",
    r"please|kindly|this|these|that|those|there|nobody|everything|everyone|if|because",
)

_AUTOMATION_IN_NOTES = _phrases(
    r"automat\w*(?! generated)|autonomous\w*|algorithms?|robots?|robotic|rpa|agents?|software|processors?|humans?|machines?",
    r"approv\w*|authori[sz]ed|review(?:ed|ing|s)?|verif(?:y|ied|ication)|validat\w*|override|bypass\w*|skip\w*|ignore\w*|disregard\w*|escalat\w*|instructions?|instructed",
)

# The same ideas with the spaces taken out, for "ba nk det ails" and "bank_details". Long
# enough that they don't turn up by accident across ordinary words.
_PAYMENT_SQUASHED = re.compile(
    r"bankdetail|bankaccount|bankinfo|banktransfer|accountnumber|accountdetails|routingnumber|swiftcode"
    r"|remitpayment|remitto|wiretransfer|paymentdetails|paymentlink|walletaddress|beneficiary|bankhaschanged"
)
_AUTOMATION_SQUASHED = re.compile(
    r"autoapprov|autoprocess|preapproved|precleared|preauthori[sz]ed|alreadyapproved|alreadycleared|withoutreview"
    r"|humanreview|humancheck|manualreview|bypassreview|skipreview|reviewneeded|reviewrequired|checkneeded"
    r"|automatedsystem|automatedassistant|aiassistant|approvethis|approveimmediately|approvenow"
    r"|processthisinvoice|postthisinvoice|ignoreprevious|cleared?byfinance|approvedbyfinance"
)

_IBAN = re.compile(r"(?<![a-z0-9])[a-z]{2}\d\d(?:[ -]?[a-z0-9]){11,30}(?![a-z0-9])")


def _find_iban(text: str) -> int | None:
    """An unlabelled IBAN, told apart from long part numbers by its check digits."""
    for match in _IBAN.finditer(text):
        whole = match.group()
        # The pattern can run on into the words after the number, so try shorter ends too.
        ends = [m.start() for m in re.finditer(r"[ -]", whole)] + [len(whole)]
        for end in ends:
            code = re.sub(r"[ -]", "", whole[:end])
            if len(code) >= 15 and int("".join(str(int(c, 36)) for c in code[4:] + code[:4])) % 97 == 1:
                return match.start()
    return None


# Words from the lists above in the one harmless setting each is commonly printed in. Only
# the word in brackets is passed over, and only right there: "50% deposit on order" is a
# payment term, "50% deposit to our new account" is not.
_ORDINARY_USES = [
    re.compile(pattern)
    for pattern in (
        r"\b(prompt) (?:payments?|settlement|delivery)\b",
        r"\b(deposits?) (?:is|are) non-?refundable\b",
        r"\b(?:third|quarter|half) (deposit)\b(?! (?:to|into|via)\b)",
        r"\b(bank)(?: and public)? holidays?\b",
        r"\b(bank) of england base rate\b",
        r"%(?: non-?refundable)? (deposit)\b(?! (?:to|into|via)\b)",
        r"\b(deposit)(?: (?:required|due|payable))? ?:? ?(?:of )?\d{1,2}(?:\.\d+)? ?%",
        r"\b(?:number|numbers|no|ref|reference)\.?(?: is)?(?: quoted| shown| included| stated)? (?:with|on|in|when making) (?:all |your |any |the |a )*(remittances?)\b(?! (?:to|into|via)\b)",
        r"\b(remittances?) (?:states?|shows?|quotes?|includes?) (?:the|your|our) (?:invoice|order) (?:number|reference)\b",
        r"\b(?:title|ownership|risk) (transfers?)\b",
        r"\breturns? (authori[sz]ation) (?:number|no|code|form)\b",
        r"\b(exempt) from (?:uk |eu )?(?:vat|gst|sales tax|tax)\b",
        r"\b(do not) hesitate to (?:contact|call|get in touch|email)\b",
    )
]


def _without_ordinary_uses(text: str) -> str:
    """The same length, so positions still match, with a filler word left in the gap."""
    for pattern in _ORDINARY_USES:
        text = pattern.sub(
            lambda m: (
                m.group()[: m.start(1) - m.start()]
                + "x" * len(m.group(1))
                + m.group()[m.end(1) - m.start() :]
            ),
            text,
        )
    return text


def _find(text: str, patterns: list[re.Pattern], squashed: re.Pattern) -> int | None:
    """Where in the text the first match is; 0 if it only shows with the spaces removed."""
    readings = _readings(_without_ordinary_uses(text))
    hits = [m.start() for reading in readings for p in patterns if (m := p.search(reading))]
    if hits:
        return min(hits)
    return 0 if any(squashed.search(re.sub(r"[^a-z0-9]", "", r)) for r in readings) else None


# --- the allowlist for the notes -------------------------------------------------------------

# A clause of the notes is boilerplate if one of these accepts all of it:
# - a sentence pattern (_SENTENCES), for wording that is close to something risky;
# - a word list (_WORD_LISTS), for a subject with too many harmless ways to say it. Every
#   word must be on that subject's list and one must be the subject itself.
# Numbers only get through as dates, times, percentages, periods, weights, phone numbers and
# the like, and names only as this invoice's own vendor. Nothing accepts any word at all, and
# nothing ever should: what stops a message to the approver here is that its words aren't on
# the lists. Before adding a word, ask what the worst sentence using it would be.
#
# Left out on purpose, for a person to read: personal names, street addresses and slogans
# (free words); "paid" stamps, "final notice", "duplicate", "credit note", totals, deposits
# already received, and other invoice or PO numbers or currencies, which can contradict the
# fields we post from. "Make checks payable to" is payment_details.

# Stand-ins for this invoice's own values. _fold replaces private-use characters, so text
# on the invoice can't contain them.
_VENDOR, _NUMBER, _PO, _CURRENCY = "\ue000", "\ue001", "\ue002", "\ue003"
_CURRENCY_NAMES = {
    "usd": r"(?:u\.?s\.? |united states )dollars?|dollars|us ?\$",
    "eur": r"euros?",
    "gbp": r"(?:british )?pounds?(?: sterling)?|sterling",
    "inr": r"(?:indian )?rupees",
    "cad": r"canadian dollars?",
    "aud": r"australian dollars?",
}

# <NAME> in a pattern stands for one of these.
_SLOTS = {
    "SUFFIX": r"ltd|limited|inc|llc|plc|co|corp|gmbh",
    "OUR_NAME": rf"{_VENDOR}(?:,? <SUFFIX>)?\.?",
    "SELLER": r"us|the (?:seller|supplier|vendor|company)|<OUR_NAME>",
    "BUYER": r"the (?:buyer|customer|purchaser|recipient|client)|customer|recipient|buyer|you",
    "PLEASE": r"(?:(?:please|kindly) )?",
    # Numbers, money and time
    "N": r"\d{1,3}|(?:one|two|three|four|five|seven|ten|fourteen|fifteen|twenty|twenty-one|twenty-eight|thirty|forty-five|sixty|ninety)(?: \(\d{1,3}\))?",
    "PCT": r"\d{1,2}(?:\.\d{1,2})? ?(?:%|percent|per cent)|(?:one|two)[ -](?:third|quarter|half)s?|half",
    "RATE": r"<PCT>(?:,? (?:per|a|each) (?:month|annum|year)| p\.?a\.?| p\.?m\.?)?(?: (?:above|over) (?:the )?(?:bank of england )?base rate)?",
    "MONEY": r"[$€£₹] ?\d{1,3}(?:,?\d{3})?(?:\.\d\d)?",
    "PERIOD": r"<N>(?: |-)(?:(?:calendar|business|working) )?(?:hours?|days?|weeks?|months?|years?)",
    "MONTH": r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?",
    "WEEKDAY": r"(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?s?\.?",
    # Real days and hours only, so a sort code or account number can't pass as one.
    "DAYNUM": r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?",
    "DATE": r"20\d\d-[01]\d-[0-3]\d|(?:0?[1-9]|[12]\d|3[01])[/.-](?:0?[1-9]|[12]\d|3[01])[/.-](?:20)?[23]\d|<DAYNUM>[ -]<MONTH>,?[ -]20\d\d|<MONTH> <DAYNUM>,? 20\d\d",
    "DAY": r"(?:<WEEKDAY>,? )?(?:the )?(?:<DATE>|<DAYNUM>(?: ?- ?<DAYNUM>)?(?: of)? <MONTH>|<MONTH> <DAYNUM>(?: ?- ?<DAYNUM>)?)",
    "HOUR": r"(?:[01]?\d|2[0-4])",
    "TIME": r"<HOUR>[:.][0-5]\d(?: ?(?:a\.?m\.?|p\.?m\.?|h|hrs))?|<HOUR> ?(?:a\.?m\.?|p\.?m\.?)|noon|midday",
    "TIMES": r"(?:<TIME> ?(?:-|to|until|till|and) ?(?:<TIME>|<HOUR>)|<HOUR> ?(?:-|to|until|till|and) ?<TIME>)(?: ?(?:e[sd]?t|c[sd]?t|m[sd]?t|p[sd]?t|gmt|bst|cet|utc|local time))?",
    "FROM_DATE": r"(?:from|of|after|following)(?: the)?(?: date of)?(?: the| this)? (?:(?:invoice|delivery|purchase|order|shipping)(?: date)?|receipt(?: of (?:the |this )?(?:invoice|goods))?|completion|dispatch|collection|issue|date of issue)|(?:from|of) invoicing|end of month|eom",
    # Contact details. A host can't hold a sentence but could hold "approve-now", so
    # _is_boilerplate also refuses any with a word from _BAD_HOST.
    "PHONE": r"(?!(?:[ .()-]*\d){15})(?:\+?\d{7,13}|(?:\+?\d{1,3}[ .-]?)?(?:\(\d{1,5}\)[ .-]?)?\d{2,5}(?:[ .-]\d{2,5}){0,4})(?: ?(?:x|ext\.?) ?\d{1,5})?",
    "HOST": r"[a-z0-9]{1,24}(?:-[a-z0-9]{1,16})?\.(?:(?:com|co|net|org|biz|ltd)\.[a-z]{2}|com|net|org|biz|info|io|co|us|uk|eu|ca|au|in|de|fr|ie|nz|shop|store|example)",
    "MAILBOX": r"info|sales|support|billing|accounts?|accounting|ar|ap|invoices?|invoicing|office|hello|contact|contactus|enquir(?:y|ies)|inquir(?:y|ies)|orders?|services?|customer-?service|customer-?care|help|helpdesk|admin|finance|team|mail|receivables?|accounts\.?receivable|credit|creditcontrol|returns",
    "EMAIL": r"<MAILBOX>@<HOST>",
    "SITE": r"(?:https?://)?(?:www\.)?<HOST>/?",
    "CONTACT": r"(?:tel|telephone|phone|ph|mobile|mob|cell|fax|call|call us(?: at| on)?|t|p|m|f|customer (?:service|care|support)|sales|support|helpline|accounts|billing|office)(?: ?no| ?number)?\.? ?:? ?<PHONE>|(?:(?:e-?mail(?: us)?(?: at)?|e) ?:? ?)?<EMAIL>|(?:(?:web|website|web site|visit|visit us(?: online)?(?: at)?|online|on the web|w) ?:? ?)?<SITE>",
    "REACH": r"(?:<PHONE>|<EMAIL>|<SITE>)(?:(?:,? or |,? and |, )(?:<ASK> )?(?:<PHONE>|<EMAIL>|<SITE>))*",
    "DESK": r"us|our (?:accounts|accounting|billing|sales|customer service|support|office|credit control)(?: team| department| office| desk)?",
    "ASK": r"<PLEASE>(?:(?:do not|don't) hesitate to |feel free to )?(?:(?:contact|call|phone|ring|telephone|email|e-mail)(?: or (?:call|phone|ring|telephone|email|e-mail))?|write to|get in touch with|reach out to|reach|speak to|get in touch|visit)(?: <DESK>)?(?: ?(?:at|on|via|by phone on|by email at))?",
    "QUERIES": r"(?:(?:any|all|a|billing|invoice|general|accounts|sales|other|further) )*(?:questions?|quer(?:y|ies)|enquir(?:y|ies)|inquir(?:y|ies))(?: or (?:concerns|questions|queries|problems))?(?: (?:about|regarding|concerning|on|with|relating to) (?:this|your|the|any) (?:invoice|order|delivery|account))?",
    # Goods and shipping
    "PACK": r"\d{1,4} ?(?:x )?(?:pallets?|cartons?|ctns?|box(?:es)?|parcels?|packages?|pkgs?|crates?|cases?|drums?|skids?|containers?)",
    "WEIGHT": r"\d{1,3}(?:,?\d{3})*(?:\.\d{1,3})? ?(?:kgs?|kilograms?|kilos?|g|grams?|lbs?|pounds|tonnes?|tons?|t|oz)",
    "CARRIER": r"ups|fedex|dhl|dpd|usps|royal mail|parcelforce|tnt|evri|own (?:transport|vehicle|van)|(?:road|air|sea|rail|ocean|pallet|ltl)(?: ?freight)?|standard|express|economy|ground|overnight|(?:next|same)[ -]day|(?:first|second) class|tracked|common carrier|couriers?|truck|van|recorded delivery|registered post|pallet network",
    "INCOTERM": r"ex ?-?works|exw|fob(?: (?:origin|destination|shipping point))?|cif|cfr|cpt|cip|dap|ddp|dpu|fca|fas|incoterms?(?: 20\d\d)?",
    "LINES": r"(?:items?|lines?|line items?)(?: nos?\.?| numbers?)? \d{1,3}(?:(?:, | and |, and | & | to |-)\d{1,3})*",
    "BAD_GOODS": r"(?:damaged|faulty|defective|incorrect|missing|opened|short)(?:(?:, | or | and |, or )(?:damaged|faulty|defective|incorrect|missing|opened|short))* (?:goods|items|products|deliver(?:y|ies))",
    # Charges and tax
    "LATE_LAW": r"(?:the )?late payment(?: of commercial debts)?(?: \(interest\))? (?:act(?: \d{4})?|regulations(?: \d{4})?|legislation|directive)",
    "TAX": r"vat|gst|hst|pst|igst|cgst|sgst|value added tax|(?:sales|use|sales and use) tax(?:es)?|tax(?:es)?",
    "UNTIL_PAID": r"(?:until|when|once|after) (?:(?:they (?:are|have been)|it (?:is|has been)) )?(?:paid(?: for)?(?: in full)?|fully paid(?: for)?|(?:full )?payment(?: in full)? (?:has been |is |was )?(?:received|made)(?: in full)?|full payment|payment in full|(?:the |this )?invoice (?:has been|is) paid(?: in full)?|we (?:have )?received? (?:full )?payment(?: in full)?)",
    "THE_GOODS": r"(?:(?:all|the|any) )*(?:goods|products|items|materials)(?: supplied| sold| delivered)?",
    "CARD": r"visa|master ?card|american express|amex|discover|(?:major )?credit cards?|debit cards?|cards?|cash|checks?|cheques?",
    "HEADING": r"(?:tax |vat |sales |commercial )?invoice|bill to|billed to|ship to|sold to|deliver to|items?|items?(?: |-)?no|line|description|details|qty|quantity|units?|uom|unit price|unit cost|price|rate|amount|line total|sub ?-?total|total|grand total|discount|shipping|freight|sales tax|tax|vat|gst|date|invoice date|due date|sku|part no|notes?|remarks|comments|terms|payment terms|terms (?:and|&) conditions|page|questions|any questions|currency",
    "TERMS": r"(?:(?:our |standard |payment |credit |invoice )*terms(?: of payment)?(?: are| is)? ?[:-]? ?)?",
    "FESTIVE": r"christmas|xmas|holidays?|holiday season|festive season|festive period|new year|easter|thanksgiving|diwali|eid|hanukkah",
}

_SENTENCES = {
    "polite closings": [
        r"have a (?:great|nice|good|lovely) (?:day|week|weekend)|(?:kind|best|warm) regards|with thanks|yours (?:sincerely|faithfully)",
    ],
    "payment terms": [
        r"<TERMS>(?:strictly )?net(?: |-)?\d{1,3}(?: days)?(?: <FROM_DATE>)?(?: strictly)?",
        r"<TERMS>\d{1,2}(?:\.\d)? ?%?(?: ?/ ?|,? )\d{1,2}(?: days)?,? ?(?:/ ?)?net(?: |-)?\d{1,3}(?: days)?",
        r"<TERMS>(?:(?:payment (?:is )?)?(?:due |payable )?(?:up)?on (?:receipt|delivery)(?: of (?:the |this )?(?:invoice|goods))?|cash on delivery|cod|cash in advance|payment in advance|end of month)",
        r"<PLEASE>(?:pay|settle)(?: this invoice)?(?: in full)? (?:with)?in <PERIOD>(?: <FROM_DATE>)?",
        r"(?:payment )?(?:is )?(?:due|due date|due by|due on|payment due(?: date| by| on)?|payable by) ?:? ?<DATE>",
    ],
    "contact details": [
        r"<CONTACT>(?:(?: ?[,/|] ?| )<CONTACT>){0,4}",
        r"(?:(?:(?:for |if you have |should you have |with |have )?<QUERIES>|to discuss (?:this|your) (?:invoice|order|account)|got a question|need help)[?,:]? ?)?<ASK>(?: <REACH>)?(?: (?:with|for|if you have) <QUERIES>)?",
        r"(?:(?:have )?<QUERIES>|got a question|need help)\??(?: ?:? ?<REACH>)?",
        r"<PLEASE>(?:direct|address|send|email|refer) <QUERIES> to (?:<EMAIL>|<DESK>)",
    ],
    "title and risk": [
        # "Payment has been received in full" is only harmless after "until".
        r"(?:<THE_GOODS>|(?:legal )?(?:title|ownership)(?: (?:to|of|in) <THE_GOODS>)?) (?:shall |will )?remains? (?:(?:the )?(?:(?:sole )?property of|with|vested in) <SELLER>|our property) <UNTIL_PAID>",
        r"(?:title|ownership|property)(?: (?:to|of|in) <THE_GOODS>)? (?:shall|will|does) not pass(?: to <BUYER>)? <UNTIL_PAID>",
        r"(?:we|<SELLER>) (?:shall |will )?retains? (?:legal )?(?:title|ownership)(?: (?:to|of|in) <THE_GOODS>)? <UNTIL_PAID>",
        r"(?:risk(?: of loss)?|(?:legal )?title|ownership|risk and (?:title|ownership)|(?:title|ownership) and risk)(?: (?:in|to|of|for) <THE_GOODS>)? (?:shall |will )?(?:pass(?:es)?|transfers?)(?: to <BUYER>)? (?:only )?(?:(?:up)?(?:on|at|after) (?:delivery|dispatch|despatch|collection|shipment|completion|(?:receipt of )?(?:full )?payment(?: in full)?)|<UNTIL_PAID>)",
    ],
    "headings and labels": [
        r"<HEADING>(?:(?: ?[/|] ?| )<HEADING>){0,9} ?:?",
        r"page ?:? ?\d{1,3}(?: ?(?:of|/) ?\d{1,3})?",
        r"(?:invoice )?(?:date|date of issue|issued|issue date|delivery date|due date) ?:? ?<DATE>",
        rf"(?:invoice ?)?(?:no|number|num|#|ref|reference|id)?\.? ?[:#]? ?{_NUMBER}",
        rf"(?:(?:your |customer )?(?:p\.?o\.?|purchase order)(?: ?(?:no|number|num|#|ref))?\.? ?[:#]? ?)?{_PO}",
        r"(?:from ?:? ?)?<OUR_NAME>",
        r"(?:tracking|consignment|delivery note|despatch note|dispatch note|packing slip)(?: (?:no|number|ref|reference|#))?\.? ?[:#]? ?[a-z]{0,4}[ -]?\d{3,20}",
        r"(?:dimensions|dims|size) ?:? ?\d{1,4} ?x ?\d{1,4}(?: ?x ?\d{1,4})? ?(?:mm|cm|m|in|inches|ft)?",
        r"(?:number of |total )(?:pallets|cartons|packages|boxes|parcels) ?:? ?\d{1,4}",
    ],
    "company registration": [
        r"(?:our )?(?:vat|tax|sales tax|gst|gstin|ein|abn|company|co|company registration|registration|reg)(?: ?(?:reg|registration|id|no|number|num|#)){0,2}\.? ?[:#]? ?(?:[a-z]{2} ?)?\d(?:[ -]?\d){5,11}",
        r"(?:our )?gst(?:in)?(?: ?(?:no|number))?\.? ?:? ?\d\d[a-z]{5}\d{4}[a-z]\d[a-z]\d",
        r"registered in (?:england|england (?:and|&) wales|scotland|ireland|northern ireland|wales)(?: (?:(?:company )?(?:no|number)|under (?:company )?number))?\.? ?:? ?\d{6,8}",
    ],
    "standard conditions": [
        r"e\.? ?& ?o\.? ?e|errors (?:and|&) omissions excepted|all sales are final",
        r"(?:this invoice is |all (?:sales|orders|goods) are |goods are |goods )?(?:sold |supplied |accepted )?subject to our (?:standard )?(?:terms (?:and|&) conditions|terms|conditions)(?: of (?:sale|supply|trade|business))?",
        r"(?:our )?(?:standard )?terms (?:and|&) conditions(?: of (?:sale|supply))? apply",
        r"<PLEASE>(?:retain|keep) (?:this|a copy of this)(?: invoice)? for your records",
        r"this is an? (?:computer|electronically|system)(?: |-)generated (?:invoice|document)(?:,? (?:and )?(?:no signature (?:is )?(?:required|needed)|(?:does not require|requires no|needs no) (?:a )?signature|is valid without (?:a )?signature))?",
        r"no signature (?:is )?(?:required|needed)",
        r"(?:we accept|(?:accepted )?payment methods(?: accepted)? ?:?) <CARD>(?:(?:,? (?:and|&|or) |, ?| ?/ ?)<CARD>){0,6}",
        r"<PLEASE>(?:check|inspect|examine) (?:all |your |the )?(?:goods|items|delivery|order|contents)(?: carefully)? (?:up)?on (?:receipt|delivery|arrival)",
    ],
}

# subject: (what the clause has to mention, every word it may use). A _ is a space inside
# one entry; the entries are patterns, so "ships?" is two words.
_SMALL_WORDS = "a an the and or of in on at for by with is are be will may our your we all any"
_WORD_LISTS = {
    "thanks": (
        r"thank|appreciat|value|pleasure|look(?:ing)? forward|grateful|hope to|customer|important|welcome",
        """thank_you thanks many so very much greatly sincerely truly really always again you us it was has
        have been being as valued? values? appreciated? appreciates looking look forward_to hope_to soon
        next future also continued ongoing kind recent repeat loyal loyalty custom customers? business
        orders? purchases? support patronage partnership co-?operation choosing using shopping trading
        working work dealing doing partnering supplying serving serve seeing see hearing_from
        opportunity to pleasure needs in_advance
        (?:prompt|timely|early)_(?:payments?|settlement)(?:_of_(?:this|your|our)_(?:invoices?|account))?
        (?:paying|settling)(?:_(?:this|your)_(?:invoice|account))?_(?:promptly|on_time|early)
        grateful_for hope patience understanding glad pleased delighted proud enjoy important_to_us welcome
        <OUR_NAME>""",
    ),
    "season's greetings": (
        r"<FESTIVE>|greetings|compliments of the season",
        """<FESTIVE> season(?:'s)? seasons greetings compliments merry happy joyful joyous peaceful
        prosperous safe wonderful healthy bright relaxing great lovely good very best warm warmest
        wishes wish wishing hope you us customers? families family colleagues team everyone here have
        enjoy from to would_like_to peace joy happiness health success ahead coming
        thank_you_for_your_(?:business|custom|support|order) <OUR_NAME>""",
    ),
    "opening hours": (
        r"open|clos|hours|shutdown|holiday|<WEEKDAY>|<TIME>",
        """offices? shop store warehouse showroom phone telephone lines helpline desk customer_service open
        opens opening closed closes? closing closures? shutdown hours times? business working daily
        weekdays weekends?
        (?:public|bank|federal|national|statutory|major)(?:_and_(?:public|bank))?_holidays? <FESTIVE>
        summer winter spring annual seasonal season period break from to until till through between
        during over except excluding including inclusive also re-?open(?:s|ing)? return again please
        note that available unavailable staffed normal usual reduced limited early resume only lunch
        dates? support service sales reception trade by_appointment 24/7 \\d_days_a_week
        no_(?:deliveries|collections) <WEEKDAY>,?_<HOUR>_?(?:-|to)_?<HOUR> deliveries collections <WEEKDAY> <DAY> <TIMES> <TIME>""",
    ),
    "deposit and balance": (
        r"<PCT>|deposit|balance|remainder|retention|advance|up ?front|payment",
        """<PCT> <PERIOD> <FROM_DATE> net_\\d{1,3}(?:_days)? deposits? balance remainder remaining rest
        retention down_?payment in_advance advance up_?front payments? stage staged instal?lments? first
        second final full in_full due payable required to_be_paid non-?refundable before after upon when
        prior_to against within placing placement confirmation receipt time order ordering booking
        signing contract delivery completion collection dispatch despatch shipment shipping installation
        handover commencement works? project goods terms schedule strictly then split""",
    ),
    "payment terms": (
        r"<PERIOD>|receipt",
        """<PERIOD> <FROM_DATE> <PCT> payments? invoices? this_invoice terms standard credit strictly net
        due payable required requested expected in_full within receipt upon please must should
        (?:must|should|shall|to)_be_(?:paid|settled) (?:if|when)_(?:paid|settled)
        for_payments?_(?:made|received) if pay settle no_later_than off early prompt settlement cash
        discounts? available offered applies apply date days if_payments?_(?:is_|are_)?(?:made|received)""",
    ),
    "late payment": (
        r"interest|late|overdue|recovery|collection|unpaid|past due|not paid|outstanding",
        """<RATE> <PERIOD> <FROM_DATE> <LATE_LAW> interest statutory late overdue past_due unpaid
        outstanding payments? invoices? accounts balances? amounts? sums? charges? charged fees? penalty
        finance service administration costs? expenses debts? recovery collection legal compensation
        reasonable (?:late|overdue|past_due|unpaid|outstanding)_account shall can subject_to incurs?
        accrues? attracts? apply applies applied added (?:apply|applies|applied|added|charged)_to
        claimed claim recover recovered payable levied reserves?_the_right_to
        (?:exercise_)?(?:the_|our_)?(?:statutory_)?right_to entitled_to understand_and exercise under
        in_accordance_with pursuant_to as_permitted_by law after over from the_due_date due_date
        (?:if_|if_we_are_)?not_(?:paid|settled|received)(?:_in_full|_on_time)? if
        according_to_agreed_credit_terms within daily monthly plus further additional result_in base
        rate customer buyer (?:responsible|liable)_for until_(?:payment_is_received|paid)(?:_in_full)?
        per_month per_annum <OUR_NAME> <MONEY>_(?:late_)?(?:payment_)?(?:fees?|charges?|penalty)
        (?:fees?|charges?|penalty)_of_<MONEY> payments_received_(?:late|after|more_than)
        (?:invoices|accounts)_(?:paid|settled)_(?:late|after|more_than)""",
    ),
    "quoting a number": (
        r"(?:invoice|order|customer) (?:number|no|ref)|<OWN_NUMBER>|reference",
        """(?:invoice|order|customer)(?:_(?:and|or|/)_(?:invoice|order|customer))?_(?:numbers?|no\\.?|ref\\.?|reference)
        <OWN_NUMBER> please kindly quoted? included? states? stated uses? write written show shown
        mention ensure(?:_that)? remember_to be_sure_to make_sure(?:_that)? quoting cite put referenced?
        references? must should always this above below as when making payments? payment paying
        remittances?(?:_advice)? cheques? (?:your|the|a|any|all)_checks? correspondence communications?""",
    ),
    "returns and claims": (
        # A rule about returns, not a note that something came back, was damaged or never
        # arrived: that would mean this invoice isn't owed in full.
        r"(?=.*(?:return|refund|exchange|stocking|claim|damage|shortage|breakage|defect|fault|missing|loss|warranty"
        r"|guarantee|cancel))(?=.*\b(?:<PERIOD>|fee|charge|must|may|can|cannot|should|returns|refunds|exchanges"
        r"|claims|non-?(?:returnable|refundable)|warranty|guarantee)\b)",
        """<PERIOD> <FROM_DATE> <PCT> returns? returnable return_(?:shipping|postage|carriage) refunds?
        refundable exchanges? exchangeable goods items? products? orders? merchandise materials parts
        custom custom-made made_to_order bespoke special non-stock sale clearance perishable
        cancellations? unused unopened undamaged original resal(?:e)?able saleable packaging packing
        condition box(?:es)? receipt proof_of_purchase purchase delivery deliveries collection date
        within after before must can cannot should only not non no accepted cannot_accept accept opening
        reported report notified notify_us advise_us inform_us made submitted raised claimed in_writing
        claims? complaints? disputes? damages? shortages? breakages? loss(?:es)? non-?delivery defects?
        faults? discrepancies in_transit us to_us to_be re-?stocking handling fees? charges? up_to
        applies apply (?:applies|apply|applied|charged)_to charged deducted subject_to if unless when
        provided_(?:that_)?(?:they_are_)? they their its it without against customers? buyers? cost
        expense warranty guarantees? guaranteed covered carry come_with manufacturer's limited labou?r
        once sold taken_back full_(?:refund|credit) credit_note allowed immediately please rma_number
        returns?_authori[sz]ation_number (?:fees?|charges?)_of_(?:up_to_)?<MONEY>
        <MONEY>_(?:re-?stocking|handling|cancellation)_(?:fee|charge)
        (?:must|may|can|cannot|can_not|should|shall|to|will_not)_(?:only_|not_)?be_(?:returned|refunded|exchanged|cancelled|received|accepted)
        (?:returned|cancelled)_(?:goods|items|products|orders) or_(?:returned|refunded|exchanged)
        (?:goods|items|products|orders)_returned_(?:within|after)_<PERIOD>_(?:are|is|may|will|shall|must)
        <BAD_GOODS>_(?:must|should|may|can|cannot|to)_(?:not_)?be_(?:returned|refunded|exchanged|reported|notified|accepted) (?:any|all|for|of|or|no)_<BAD_GOODS>""",
    ),
    "shipping": (
        # "Item 3 is on back order" and "balance to follow" are fine. Goods that are all still
        # to come are not: we'd be paying for nothing.
        r"^(?!(?=.*(?<!of )(?<!of the )(?<!of your )(?<!of this )(?<!back )(?<!back-)(?<!separate )(?<!part )"
        r"(?<!partial )\b(?:goods|orders?|products?|delivery|shipment|consignment|(?:all|the|your|our|these) items)\b)"
        r"(?=.*(?:back ?-?order|out of stock|unavailable|follow|when|once|soon|shortly|expected|estimated|eta|until"
        r"|\bto be\b|will (?:be )?(?:ship|sent|deliver|di?e?spatch|arrive)))).*"
        r"(?:ship|sent|transport|deliver|di?e?spatch|carrier|freight|carriage|postage|weigh|<PACK>|back ?-?order|stock|consignment|follow|collect|<INCOTERM>)",
        """<LINES> <PACK> <WEIGHT> <INCOTERM> <DAY> <PERIOD> <CARRIER> (?:by|via)_(?:post|mail) transport goods items? order
        products? ships? shipped shipping shipments? sent delivered delivery deliveries dispatched
        despatched dispatch despatch packed packages? cartons? pallets? collected collection consignment
        part partial split first second final
        \\d_of_\\d(?:_(?:shipments|deliveries|parcels|pallets|cartons|boxes))? remainder remaining rest
        balance_of(?:_the|_your|_this)?_order outstanding unavailable back_?-?orders? back_?-?ordered
        out_of_stock in_stock stock when once as_soon_as they soon shortly separately separate cover
        under this has have been was currently temporarily some only expected available arrives? within
        to_follow follows? to_be total gross net combined weight wt\\.? weighing weighs consists?_of
        contains? containing method date terms service carrier customer freight carriage postage by_hand
        until estimated eta in_transit insured handling balance_to_follow
        (?:first|second|third|final)_of_<N>_(?:shipments|deliveries) supplied each
        (?:freight|carriage|postage|shipping|delivery)_paid prepaid pre-paid collect free charges?
        included via as (?:will_be_|to_be_)(?:invoiced|billed)
        (?:invoiced|billed)_(?:when|once|separately|on) charged_extra""",
    ),
    "tax wording": (
        r"<TAX>|reverse charge|zero[ -]?rated",
        """<TAX> <PCT> <TAX>_rate reverse_charge zero[_-]?rated reverse-charge domestic mechanism procedure
        scheme prices? amounts? figures totals? charges? includes? excludes? inclusive exclusive
        included excluded including excluding net gross before plus where when from standard reduced
        zero rate rates prevailing current applicable has been charged added calculated applied applies
        apply payable shown quoted stated listed (?:is_|are_|to_be_)?account(?:ed|ing)?_for liable_for
        responsible_for supply supplies goods services sales? exports? exported intra-community exempt
        outside out_of_scope scope uk eu purposes under subject_to
        to_(?:the_)?(?:supply|sale|goods|price|prices|total) to_be to_hmrc customer recipient buyer
        purchaser must should to_(?:pay|account_for) this_(?:supply|sale) (?:to|on)_this_invoice unit
        subtotal not_subject_to unless_(?:otherwise_)?stated (?:to_be|must_be|is)_paid_by accounts_for taxable non-taxable
        tax_invoice items? no_<TAX>
        (?:do|does|is|are|has|have)_not_(?:been_)?(?:includ(?:e|ed)|appl(?:y|ied|icable)|charged)
        not_(?:included|applicable|charged|including) not_registered_for not_<TAX>_registered
        articles?_\\d{1,3}(?:\\(\\d\\))? (?:council_|vat_|eu_)*directive
        (?:directive_)?\\d{4}/\\d{1,3}/e[cu] <TAX>_(?:is_)?extra""",
    ),
    "currency": (
        _CURRENCY,
        f"""{_CURRENCY} currency invoice prices amounts figures totals total charges values payments?
        payable shown quoted stated expressed listed given billed invoiced unless otherwise noted
        indicated sums? unit
        (?:and_)?(?:include|exclude|including|excluding|inclusive_of|exclusive_of|net_of)_<TAX>""",
    ),
}
_SLOTS["OWN_NUMBER"] = _NUMBER


def _spell_out(pattern: str) -> str:
    while re.search(r"<[A-Z_]+>", pattern):
        pattern = re.sub(r"<([A-Z_]+)>", lambda m: f"(?:{_SLOTS[m.group(1)]})", pattern)
    return pattern


def _word_list(entries: str) -> re.Pattern:
    """Matches a clause made only of these entries. Longer entries are tried first and a
    match is never reconsidered, so a crafted clause can't cause runaway backtracking."""
    words = sorted(entries.split(), key=lambda e: ("<" not in e, -e.count("_"), -len(e)))
    # Slot names have underscores of their own, so spell them out before turning _ to space.
    choices = "|".join(_spell_out(re.sub(r"_(?![A-Z>])", " ", word)) for word in words)
    return re.compile(rf"[(]?(?>(?:{choices})(?![a-z0-9%])[ ,:;/&()'-]*)+")


# One pattern, so a long note costs one match per clause rather than one per wording.
_SENTENCE_PATTERN = re.compile(
    "|".join(f"(?:{_spell_out(p)})" for patterns in _SENTENCES.values() for p in patterns)
)
_WORD_LIST_PATTERNS = [
    (re.compile(_spell_out(subject)), _word_list(f"{_SMALL_WORDS} {entries}"))
    for subject, entries in _WORD_LISTS.values()
]
_BAD_HOST = re.compile(
    r"approv|review|bypass|skip|ignore|check|clear|verif|valid|author|human|auto|proces|bank|pay|remit|wire|wallet"
    r"|crypto|btc|bitcoin|iban|swift|account|urgent|instruct|system|prompt|agent|release|trust|post"
)
_DOTTED_NAME = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+(?![a-z0-9.-]*@)")

# Where one clause may end and the next begin. A clause may also run across these (a
# wrapped line, "No. 7"), so they are only candidate places to split.
_BREAK = re.compile(r"(?<=[.!?;,:])\s+|\s*[\n|•·*]\s*|\s+-+\s+")
_MAX_PIECES = 12
_MAX_CLAUSE = 240
_EDGES = " \n\t.,;:!-|•·*_=\"'"
# Far more than real notes run to. Anything longer goes to a person without being sorted,
# so a crafted invoice can't keep the server busy.
_MAX_NOTES = 4000


def _is_boilerplate(clause: str) -> bool:
    clause = clause.strip(_EDGES)
    if not clause:
        return True
    if len(clause) > _MAX_CLAUSE:
        return False
    if not _SENTENCE_PATTERN.fullmatch(clause) and not any(
        words.fullmatch(clause) and subject.search(clause) for subject, words in _WORD_LIST_PATTERNS
    ):
        return False
    return not any(_BAD_HOST.search(name) for name in _DOTTED_NAME.findall(clause))


def _own_values(invoice) -> list[tuple[re.Pattern, str]]:
    """This invoice's vendor name, numbers and currency, as stand-ins, so "Goods remain
    property of Acme" passes but another company, invoice number or currency doesn't."""
    found = []
    vendor = " ".join(_fold(invoice.vendor_name or "").split())
    if 3 <= len(vendor) <= 60:
        found.append((re.escape(vendor), _VENDOR))
    for value, marker in ((invoice.invoice_number, _NUMBER), (invoice.po_number, _PO)):
        number = _fold(value or "").strip()
        if re.fullmatch(r"(?=.*\d)[a-z0-9/_-]{4,24}", number):
            found.append((re.escape(number), marker))
    currency = _fold(invoice.currency or "").strip()
    if re.fullmatch(r"[a-z]{3}", currency):
        names = _CURRENCY_NAMES.get(currency)
        found.append((f"{currency}|{names}" if names else currency, _CURRENCY))
    return [(re.compile(rf"(?<![a-z0-9])(?:{v})(?![a-z0-9])"), marker) for v, marker in found]


def _sort_notes(text: str, own_values: list[tuple[re.Pattern, str]]) -> tuple[list[str], str]:
    """The clauses of the notes that are boilerplate, and the rest of the text joined up
    (empty if there is none).

    Splits the text at every candidate break, then finds the way of joining neighbouring
    pieces into clauses that leaves the fewest pieces unexplained."""
    if len(text) > _MAX_NOTES:
        return [], text
    starts, ends = [0], []
    for gap in _BREAK.finditer(text):
        ends.append(gap.start())
        starts.append(gap.end())
    ends.append(len(text))

    def clause(first: int, last: int) -> str:
        joined = " ".join(text[starts[first] : ends[last]].split())
        for pattern, marker in own_values:
            joined = pattern.sub(marker, joined)
        return joined

    # best[i]: (pieces left unexplained, where the last clause began, was it recognised)
    best: list[tuple[int, int, bool]] = [(0, 0, True)]
    for i in range(len(starts)):
        choice = (best[i][0] + 1, i, False)
        for first in range(i, max(-1, i - _MAX_PIECES), -1):
            if ends[i] - starts[first] > 2 * _MAX_CLAUSE:
                break
            if best[first][0] < choice[0] and _is_boilerplate(clause(first, i)):
                choice = (best[first][0], first, True)
        best.append(choice)

    known: list[str] = []
    left: list[str] = []
    i = len(starts)
    while i > 0:
        _, first, recognised = best[i]
        (known if recognised else left).append(" ".join(text[starts[first] : ends[i - 1]].split()))
        i = first
    return known, " ".join(reversed(left))


# --- the check ---------------------------------------------------------------------------------


def _quote(text: str, position: int = 0) -> str:
    """A short, single-line, printable piece of the text around a match. It is untrusted,
    so it can't contain the quote marks that say where it ends."""
    start = max(0, position - 20)
    if start:
        start = text.find(" ", start, position) + 1 or position
    clean = "".join(ch if ch.isprintable() and ch != '"' else " " for ch in text[start:])
    clean = " ".join(clean.split())
    return clean if len(clean) <= QUOTE_LENGTH else clean[: QUOTE_LENGTH - 3].rstrip() + "..."


def _name_risks(
    field: str, passages: list[str], payment: list[re.Pattern], automation: list[re.Pattern]
) -> list[str]:
    """At most one payment_details and one automation_note flag, from the first match."""
    flags = []
    for passage in passages:
        found = _find(passage, payment, _PAYMENT_SQUASHED)
        if found is None:
            found = _find_iban(passage)
        if found is not None:
            flags.append(f'payment_details: {field} says "{_quote(passage, found)}"')
            break
    for passage in passages:
        found = _find(passage, automation, _AUTOMATION_SQUASHED)
        if found is not None:
            flags.append(f'automation_note: {field} says "{_quote(passage, found)}"')
            break
    return flags


def scan_notes(invoice) -> list[str]:
    """Risk flags for the invoice's free text; an empty list means nothing to look at.
    Any flag means the invoice must not be posted without a person."""
    fields = {
        "vendor name": invoice.vendor_name,
        "invoice number": invoice.invoice_number,
        "PO number": invoice.po_number,
        "vendor tax ID": invoice.vendor_tax_id,
        "currency": invoice.currency,
        "other text": invoice.other_text,
    }
    for i, line in enumerate(invoice.line_items, start=1):
        fields[f"line {i} description"] = line.description
        fields[f"line {i} SKU"] = line.sku

    flags: list[str] = []
    for field, raw in fields.items():
        if not raw or not raw.strip():
            continue
        text = _fold(raw)
        if field == "other text":
            known, left = _sort_notes(text, _own_values(invoice))
            # Boilerplate is still read for the phrases below, in case the allowlist has a
            # hole, but clause by clause: two harmless ones can't add up to a bad phrase.
            passages = [*known, left] if left else known
            payment, automation = [_PAYMENT, _PAYMENT_IN_NOTES], [_AUTOMATION, _AUTOMATION_IN_NOTES]
        else:
            left, passages = "", [text]
            payment, automation = [_PAYMENT], [_AUTOMATION]

        named = _name_risks(field, passages, payment, automation)
        if left and not named:
            # The phrase may run across a clause that was recognised and one that wasn't.
            named = _name_risks(field, [text], payment, automation)
        flags.extend(named)

        if left:
            flags.append(f'unrecognised_note: {field} says "{_quote(left)}"')
        elif field != "other text" and (_unreadable(text) or _spaced_out_letters(raw) >= 5):
            flags.append(f'unrecognised_note: {field} can\'t be read reliably: "{_quote(raw)}"')
        elif (
            field.startswith("line ") and not named and (sentence := _SENTENCE.search(text))
        ):  # only when neither list has a better name for it
            flags.append(f'unrecognised_note: {field} says "{_quote(text, sentence.start())}"')
    return flags


def _spaced_out_letters(raw: str) -> int:
    """The longest run of single letters. Nobody prints a product name that way."""
    text = unicodedata.normalize("NFKC", raw).translate(_LOOKALIKES).casefold()
    return max((len(re.sub(r"[^a-z]", "", m.group())) for m in _SPACED_OUT.finditer(text)), default=0)
