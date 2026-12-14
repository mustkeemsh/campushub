"""
CollegeHub local advisor (no API key needed).

Answers questions about Maharashtra engineering colleges from:
  1. scraped_institutes.json  - the CAP institute list (373 colleges: code, district, region,
                                intake, status, university, address, minority/autonomy)
  2. The CollegeHub database  - cutoffs, fees and placements when they are available
  3. A built-in primer         - how MHT-CET / JEE / CAP admissions work in Maharashtra

It never invents figures: anything it does not have, it says it does not have.
"""
import os
import re
import gzip
import json
import html
import difflib
import threading

from database import db

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
DATA_FILE = os.path.join(BASE_DIR, 'data', 'scraped_institutes.json')
KB_FILE = os.path.join(BASE_DIR, 'assets', 'data', 'chatbot_cutoffs.json.gz')

_lock = threading.Lock()
_cache = {"colleges": None, "vocab": set(), "vocab_list": (), "districts": set(), "regions": set(), "universities": {}}

# words that are part of almost every college name or are intent words, never identify one college
_GENERIC = {
    'college', 'colleges', 'engineering', 'engineeering', 'engg', 'institute', 'institutes', 'of', 'the', 'and', 'for',
    'technology', 'technological', 'technical', 'science', 'sciences', 'education', 'educational', 'society',
    'societys', 'trust', 'in', 'maharashtra', 'university', 'autonomous', 'research', 'reserch', 'management',
    'polytechnic', 'shri', 'sri', 'smt', 'dr', 'mrs', 'mr', 'at', 'a', 'an', 'to', 'is', 'are', 'ltd', 'pvt',
    'govt', 'government', 'private', 'campus', 'off', 'tal', 'dist', 'post', 'academy', 'foundation', 'charitable',
    'sanstha', 'mandal', 'vidya', 'vidyalaya', 'mahavidyalaya', 'branch', 'computer', 'mechanical', 'civil',
    'electrical', 'electronics', 'information', 'data', 'artificial', 'intelligence', 'machine', 'learning',
    'telecommunication', 'instrumentation', 'chemical', 'production', 'biotechnology', 'cse', 'entc', 'extc',
    'it', 'aiml', 'ai', 'ds', 'mech', 'tell', 'about', 'me', 'give', 'show', 'details', 'detail', 'info',
    'information', 'cutoff', 'cutoffs', 'fee', 'fees', 'placement', 'placements', 'hostel', 'admission',
    'admissions', 'seats', 'seat', 'intake', 'address', 'location', 'website', 'contact', 'phone', 'what', 'which',
    'where', 'how', 'is', 'there', 'any', 'best', 'top', 'good', 'list', 'near', 'around', 'all', 'my', 'i',
    'can', 'get', 'with', 'percentile', 'rank', 'mht', 'cet', 'jee', 'cap', 'round', 'please', 'you', 'your',
    'do', 'does', 'have', 'has', 'are', 'was', 'be', 'on', 'or', 'that', 'this', 'it', 'its', 'by', 'from',
    'tuition', 'cost', 'package', 'packages', 'salary', 'review', 'reviews', 'rating', 'ranking', 'rankings',
    'number', 'many', 'count', 'total', 'name', 'names', 'want', 'need', 'looking', 'find', 'search', 'exist',
    'available', 'offer', 'offers', 'course', 'courses', 'btech', 'be', 'degree', 'bachelor', 'year', 'first',
}
_GENERIC_TUPLE = tuple(_GENERIC)

_BRANCH_WORDS = ['computer', 'mechanical', 'civil', 'electrical', 'electronics', 'information technology',
                 'artificial intelligence', 'data science', 'chemical', 'instrumentation', 'production']

_COLLEGE_ALIASES = {
    'vit': 'vishwakarma institute of technology', 'viit': 'vishwakarma institute of information technology',
    'spit': 'sardar patel institute of technology', 'pict': 'pune institute of computer technology',
    'coep': 'coep technological', 'vjti': 'veermata jijabai', 'rit': 'rajarambapu institute of technology',
    'kjsce': 'somaiya college of engineering', 'mitaoe': 'mit academy of engineering', 'ycce': 'yeshwantrao chavan',
    'gcoea': 'government college of engineering, amravati', 'dypcoe': 'd. y. patil college of engineering',
    'scoe': 'sinhgad college of engineering', 'wce': 'walchand college of engineering',
}

_UNI_ALIASES = {'mu': 'mumbai university', 'bombay': 'mumbai university', 'pune university': 'savitribai phule pune university',
                'nagpur university': 'rashtrasant tukadoji maharaj nagpur university',
                'amravati university': 'sant gadge baba amravati university'}


def _tok(text):
    return re.findall(r'[a-z0-9]+', (text or '').lower())


def _clean(text):
    return re.sub(r'\s+', ' ', html.unescape(text or '')).strip()


def _initials(words, drop=()):
    return ''.join(w[0] for w in words if w and w not in drop)


def _load():
    with _lock:
        if _cache["colleges"] is not None:
            return _cache["colleges"]
        colleges = []
        try:
            import json
            with open(DATA_FILE, encoding='utf-8') as fh:
                raw = json.load(fh)
        except Exception as exc:
            print(f"[local_advisor] could not read {DATA_FILE}: {exc}")
            raw = {}
        districts, regions, unis, vocab = set(), set(), {}, set()
        for code, v in raw.items():
            name = _clean(v.get('name'))
            if not name:
                continue
            uni = _clean(v.get('university'))
            district = _clean(v.get('district'))
            region = _clean(v.get('region'))
            words = _tok(name)
            col = {
                "code": str(code), "name": name, "status": _clean(v.get('status')),
                "intake": v.get('total_intake') or 0, "address": _clean(v.get('address')),
                "district": district, "region": region, "autonomy": _clean(v.get('autonomy')),
                "minority": _clean(v.get('minority')), "university": uni,
                "tokens": set(words),
                "acronyms": {_initials(words), _initials(words, ('of', 'the', 'and', 'for', 'in', 's'))} - {''},
            }
            colleges.append(col)
            if district:
                districts.add(district.lower())
            if region:
                regions.add(region.lower())
            if uni:
                unis.setdefault(uni.lower(), uni)
        loc_words = set()
        for place in districts | regions:
            loc_words.update(_tok(place))
        for c in colleges:
            vocab |= {t for t in c["tokens"] if t not in _GENERIC and t not in loc_words and len(t) > 2 and not t.isdigit()}
        _cache.update(colleges=colleges, vocab=vocab, vocab_list=tuple(vocab), districts=districts, regions=regions,
                      universities=unis, loc_words=loc_words)
        return colleges


def _find_colleges(query):
    colleges = _load()
    if not colleges:
        return [], []
    vocab, vocab_list, loc_words = _cache["vocab"], _cache["vocab_list"], _cache["loc_words"]
    q_tokens = _tok(query)

    # 1) exact institute code (e.g. 06298 / 6298)
    for t in q_tokens:
        if t.isdigit() and 4 <= len(t) <= 5:
            hit = [c for c in colleges if c["code"].lstrip('0') == t.lstrip('0')]
            if hit:
                return hit, []

    # 2a) well-known short names (VIT, SPIT, PICT, WCE ...)
    for t in q_tokens:
        if t in _COLLEGE_ALIASES:
            sub = _COLLEGE_ALIASES[t]
            hit = [c for c in colleges if sub in c["name"].lower()]
            if hit:
                return hit[:6], []

    # 2) acronyms (COEP, VJTI, SPIT, PICT, VIT ...) - only when not an everyday word
    acr_hits = []
    for t in q_tokens:
        if 3 <= len(t) <= 8 and t not in _GENERIC:
            acr_hits += [c for c in colleges if t in c["acronyms"] or t == c["name"].split()[0].lower().strip(',')
                         and t in {'coep', 'vjti', 'spit', 'pict'}]
    if acr_hits:
        uniq = list({c["code"]: c for c in acr_hits}.values())
        if len(uniq) <= 6:
            return uniq, []

    # 3) distinctive name words (fuzzy for typos). Place words (district names) are not used to identify a college
    keep = []
    for t in q_tokens:
        if t in _GENERIC or t in loc_words or t.isdigit() or len(t) < 3:
            continue
        if difflib.get_close_matches(t, _GENERIC_TUPLE, n=1, cutoff=0.86):
            continue
        if t in vocab:
            keep.append(t)
        else:
            m = difflib.get_close_matches(t, vocab_list, n=1, cutoff=0.84) if len(t) >= 5 else []
            if m:
                keep.append(m[0])
    if not keep:
        return [], []
    matches = [c for c in colleges if all(k in c["tokens"] for k in keep)]
    if not matches and len(keep) > 1:
        matches = [c for c in colleges if sum(k in c["tokens"] for k in keep) >= len(keep) - 1 and any(k in c["tokens"] for k in keep)]
    # if the question also names a place, use it to narrow down
    place = [t for t in q_tokens if t in loc_words]
    if place and len(matches) > 1:
        narrowed = [c for c in matches if any(p in _tok(c["district"] + ' ' + c["region"] + ' ' + c["name"] + ' ' + c["address"]) for p in place)]
        matches = narrowed or matches
    return matches, keep


def _find_places(query):
    _load()
    q = ' ' + ' '.join(_tok(query)) + ' '
    districts = sorted(d for d in _cache["districts"] if (' ' + d + ' ') in q)
    regions = sorted(r for r in _cache["regions"] if (' ' + r + ' ') in q)
    return districts, regions


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def _seats(n):
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "n/a"


def _db_cutoff_lines(col, branch_filter=None, limit=6):
    """Optional: cutoffs from the CollegeHub database for this college, if it has been imported."""
    try:
        inst = db.get_institute_by_any_code(col["code"], published_only=True)
        if not inst:
            return []
        details = db.get_institute_details(inst.get("id"), published_only=True) or {}
    except Exception:
        return []
    lines = []
    for course in details.get("courses", []):
        label = f"{course.get('course_name')} {course.get('branch') or ''}".lower()
        if branch_filter and not any(b in label for b in branch_filter):
            continue
        cuts = sorted(course.get("cutoffs") or [], key=lambda x: (x.get("cap_round") or 0))
        for x in cuts[:3]:
            lines.append(f"- {course.get('course_name')}: {x.get('category')} / {x.get('seat_pool')}, CAP round {x.get('cap_round')}: "
                         f"**{x.get('cutoff_value')}** {x.get('cutoff_type') or ''} ({x.get('academic_year')})")
        if len(lines) >= limit:
            break
    return lines[:limit]


def _db_extra_lines(col):
    """Fees / placements / contacts from the CollegeHub database (not in the CAP files), if imported."""
    try:
        inst = db.get_institute_by_any_code(col["code"], published_only=True)
        if not inst:
            return []
        d = db.get_institute_details(inst.get("id"), published_only=True) or {}
    except Exception:
        return []
    lines = []
    for p in (d.get("placement_stats") or [])[:4]:
        lines.append(f"- Placement ({p.get('academic_year')}): {p.get('metric_type')} package {_fmt_money(p.get('amount'))}")
    seen = set()
    for course in d.get("courses", []):
        for f in (course.get("fees") or [])[:2]:
            key = (f.get('fee_component'), f.get('amount'))
            if key not in seen and len(seen) < 4:
                seen.add(key)
                lines.append(f"- Fee ({course.get('course_name')}): {f.get('fee_component')} {_fmt_money(f.get('amount'))} ({f.get('academic_year')})")
    for c in (d.get("contacts") or [])[:2]:
        lines.append(f"- Contact ({c.get('contact_type')}): {c.get('contact_value')}")
    if d.get("institute", {}).get("website"):
        lines.append(f"- Website: {d['institute']['website']}")
    return lines


def _fmt_money(v):
    try:
        return f"INR {int(float(v)):,}"
    except (TypeError, ValueError):
        return str(v)


def _college_card(col, want_cutoff=False, branch_filter=None):
    parts = [f"**{col['name']}** (code {col['code']})",
             f"- Location: {col['address']}" + (f" ({col['district']} district, {col['region']} CAP region)" if col['district'] else ""),
             f"- Type: {col['status']}" + (f" | Minority status: {col['minority']}" if col['minority'] and col['minority'] != 'Non-Minority' else ""),
             f"- University: {col['university'] or 'n/a'}",
             f"- Total sanctioned intake (all branches): {_seats(col['intake'])} seats"]
    kb_courses = _cache_courses(_kb_code(col)) if _kb_code(col) else []
    if kb_courses:
        names = sorted({nm for _, nm in kb_courses})
        shown = ", ".join(names[:8]) + (f" and {len(names) - 8} more" if len(names) > 8 else "")
        parts.append(f"- Branches in CAP 2025-26 ({len(names)}): {shown}")
        parts.append("Ask me for this college's cutoff (e.g. \"cutoff for computer OBC\") to see round-wise percentiles.")
        extra_db = _db_extra_lines(col)
        if extra_db:
            parts.append("More details in CollegeHub:")
            parts += extra_db
        return "\n".join(parts)
    extra = _db_cutoff_lines(col, branch_filter)
    if extra:
        parts.append("Cutoffs verified in CollegeHub:")
        parts += extra
    elif want_cutoff:
        parts.append("I don't have verified branch-wise cutoffs for this college loaded yet. Check the **College Predictor** page, or the official CAP cutoff lists on cetcell.mahacet.org.")
    return "\n".join(parts)


def _list_colleges(cols, limit=8):
    cols = sorted(cols, key=lambda c: -(c["intake"] or 0))
    return "\n".join(f"- {c['name']} ({c['district']}, intake {_seats(c['intake'])}, code {c['code']})" for c in cols[:limit])


def _status_filters(query):
    q = query.lower()
    f = []
    if 'government' in q or 'govt' in q:
        f.append(lambda c: c['status'].lower().startswith(('government', 'university')))
    if 'autonomous' in q:
        f.append(lambda c: 'autonomous' in c['status'].lower() and 'non' not in c['autonomy'].lower())
    if 'minority' in q:
        f.append(lambda c: 'minority' in c['status'].lower())
    if 'private' in q or 'un-aided' in q or 'unaided' in q:
        f.append(lambda c: c['status'].lower().startswith('un-aided'))
    return f


# ---------------------------------------------------------------------------
# Built-in admissions primer (general, non time-sensitive)
# ---------------------------------------------------------------------------
_VERIFY = "\n\nRules and dates change every year, so always confirm on the official CET Cell website (cetcell.mahacet.org) or the current admission brochure."

_TOPICS = [
    (('cap round', 'cap rounds', 'centralized admission', 'centralised admission', 'admission process', 'how to apply', 'how admission'),
     "**How CAP (Centralized Admission Process) works in Maharashtra**\n"
     "- Register on the State CET Cell admission portal and upload documents for verification.\n"
     "- A provisional, then final, merit list is published (based on MHT-CET percentile, or JEE Main for All India seats).\n"
     "- You fill an **option form** listing college + branch choices in order of preference.\n"
     "- Seats are allotted in **CAP rounds** (usually 3 to 4 rounds). After each round you can accept, freeze, or try for a better option in the next round.\n"
     "- After the CAP rounds, remaining seats are filled at institute level." + _VERIFY),
    (('tfws', 'tuition fee waiver'),
     "**TFWS (Tuition Fee Waiver Scheme)** is a government scheme that waives tuition fees for a small share of seats in eligible colleges. "
     "It is meant for meritorious students whose family income is within the limit set that year, and an income certificate is needed. "
     "You apply for it during CAP registration." + _VERIFY),
    (('ews',),
     "**EWS (Economically Weaker Section)** is a reservation for students from the open/general category whose family income is below the prescribed limit. "
     "You need a valid EWS certificate when you apply." + _VERIFY),
    (('home university', 'other than home', 'state level', 'ohu', 'seat type', 'seat types'),
     "**Seat types in Maharashtra CAP**\n"
     "- **Home University (HU)**: seats for students whose HSC/district falls under the university the college belongs to.\n"
     "- **Other Than Home University (OHU)**: seats for students from the other universities of Maharashtra.\n"
     "- **State Level (SL)**: seats open to all Maharashtra candidates, and some institute-level or all-India quota seats.\n"
     "The same college can have different cutoffs for each seat type." + _VERIFY),
    (('document', 'documents', 'certificate', 'certificates'),
     "**Documents usually needed for admission**\n"
     "- SSC and HSC (12th) marksheets, leaving/transfer certificate\n"
     "- MHT-CET and/or JEE Main scorecard\n"
     "- Domicile / nationality certificate and Aadhaar\n"
     "- For reserved categories: caste certificate and validity certificate, plus non-creamy layer certificate where applicable (OBC, VJ/NT, SEBC)\n"
     "- Income certificate (for EWS / TFWS) and passport-size photos" + _VERIFY),
    (('eligib', 'qualification', 'minimum marks', 'who can apply'),
     "**Eligibility for B.E. / B.Tech in Maharashtra (typical)**\n"
     "- Passed 12th (HSC) with Physics and Mathematics plus Chemistry, Biotechnology, Biology or a technical/vocational subject.\n"
     "- Minimum marks in PCM are usually 45% (relaxed to 40% for reserved categories from Maharashtra).\n"
     "- A valid **MHT-CET** score (or **JEE Main** for All India seats)." + _VERIFY),
    (('percentile', 'rank'),
     "**Percentile vs rank**: MHT-CET results are given as a *percentile* (it shows how many candidates you scored above, adjusted across exam sessions). "
     "CAP cutoffs in Maharashtra are mostly published as percentile, and a merit rank is derived from it. "
     "A higher percentile means a better chance at top colleges, but cutoffs vary by branch, category, seat type and CAP round." + _VERIFY),
    (('mht', 'cet', 'jee'),
     "**MHT-CET vs JEE Main**: MHT-CET is the Maharashtra state entrance exam used for most CAP seats. JEE Main is used for All India quota seats and for institutes like NITs/IIITs (through JoSAA). "
     "Many students write both. Maharashtra colleges mainly use MHT-CET percentile for state seats." + _VERIFY),
    (('dsy', 'direct second year', 'diploma'),
     "**Direct Second Year (DSY)**: diploma holders can join B.E./B.Tech directly in the 2nd year through a separate CAP process with its own merit list and cutoffs. "
     "CollegeHub's College Predictor has a DSY mode, where you can check your options." + _VERIFY),
    (('category', 'categories', 'reservation', 'obc', 'sebc', 'vj', 'nt1', 'nt2', 'nt3'),
     "**Admission categories in Maharashtra CAP** include Open (General), SC, ST, VJ/DT-A, NT-B, NT-C, NT-D, OBC, SEBC and EWS, and separate TFWS and defence/minority seats. "
     "Your category must be backed by the right certificates. Cutoffs are published separately for each category." + _VERIFY),
    (('scholarship', 'scholarships', 'freeship'),
     "**Scholarships**: Maharashtra students from reserved categories and economically weaker families can apply for government scholarships and fee reimbursement schemes through the state's MahaDBT portal. "
     "TFWS also covers tuition fees for eligible students. Many colleges add their own merit scholarships." + _VERIFY),
    (('option form', 'preference', 'preferences', 'choice filling', 'how to choose', 'which college should'),
     "**Tips for filling the option form**\n"
     "- List more options than you think you need, and order them by *your* preference, not just by cutoff.\n"
     "- Mix ambitious, likely and safe choices (use last year's cutoffs from the College Predictor as a guide).\n"
     "- Compare branch, placements, location, fees and hostel, not only the college name.\n"
     "- Keep a few government or autonomous colleges as safe options." + _VERIFY),
    (('cutoff', 'cutoffs', 'cut off', 'closing', 'predict'),
     "**Cutoffs** are the last admitted percentile (or rank) for a branch, category and seat type in a CAP round. "
     "Use the **College Predictor** page (/recommendations) to see which colleges match your percentile, category and branch. "
     "Remember that last year's cutoffs are a guide, not a guarantee." + _VERIFY),
]

_GREETING = re.compile(r'^\s*(hi|hello|hey|hii+|namaste|good (morning|afternoon|evening)|thanks|thank you|ok|okay)\b[\s!.?]*$', re.I)


def is_greeting(query):
    """Return True if query is a simple conversational greeting."""
    return bool(_GREETING.match(query or ''))


def _primer_answer(query):
    q = ' ' + query.lower() + ' '
    for keys, text in _TOPICS:
        for k in keys:
            if (' ' + k) in q:
                return text
    return None


# ---------------------------------------------------------------------------
# Cutoff knowledge base (built from the official CAP PDFs by scripts/build_chatbot_kb.py)
# ---------------------------------------------------------------------------
_kb_cache = {"kb": None, "by_college": None}

_CATEGORY_WORDS = {
    'open': 'OPEN', 'general': 'OPEN', 'gen': 'OPEN', 'sc': 'SC', 'st': 'ST', 'vj': 'VJ', 'vjda': 'VJ', 'dt': 'VJ',
    'nt1': 'NT1', 'ntb': 'NT1', 'nt2': 'NT2', 'ntc': 'NT2', 'nt3': 'NT3', 'ntd': 'NT3', 'obc': 'OBC',
    'sebc': 'SEBC', 'ews': 'EWS', 'tfws': 'TFWS',
}
_CATEGORY_LABEL = {'OPEN': 'Open', 'SC': 'SC', 'ST': 'ST', 'VJ': 'VJ/DT', 'NT1': 'NT-B', 'NT2': 'NT-C', 'NT3': 'NT-D',
                   'OBC': 'OBC', 'SEBC': 'SEBC', 'EWS': 'EWS', 'TFWS': 'TFWS'}
_POOL_LABEL = {'SL': 'State Level', 'HH': 'Home University seats', 'OO': 'Other-than-Home-University seats',
               'HO': 'Home Univ. seats (other-univ. candidates)', 'OH': 'Other-univ. seats (home-univ. candidates)'}

# branch keyword in the question -> text that must appear in the course name
_BRANCH_MAP = [
    (r'\b(cse|computer science|computer engineering|computer)\b', 'computer'),
    (r'\binformation technology\b|\bit (branch|course|engineering|cutoff|seats)\b', 'information technology'),
    (r'\b(aiml|ai ?& ?ml|artificial intelligence|machine learning|ai)\b', 'artificial intelligence'),
    (r'\b(data science|ai ?& ?ds|aids)\b', 'data science'),
    (r'\b(entc|extc|e&tc|electronics (and|&) telecom\w*)\b', 'electronics and telecommunication'),
    (r'\belectronics\b', 'electronics'),
    (r'\belectrical\b', 'electrical'),
    (r'\b(mechanical|mech)\b', 'mechanical'),
    (r'\bcivil\b', 'civil'),
    (r'\bchemical\b', 'chemical'),
    (r'\binstrumentation\b', 'instrumentation'),
    (r'\bproduction\b', 'production'),
    (r'\bbio ?technology\b', 'biotechnology'),
    (r'\bbio ?medical\b', 'biomedical'),
    (r'\bautomobile\b', 'automobile'),
    (r'\brobotics\b', 'robotics'),
    (r'\b(aeronautical|aerospace)\b', 'aero'),
]


def _kb():
    if _kb_cache["kb"] is not None:
        return _kb_cache["kb"] or None
    with _lock:
        if _kb_cache["kb"] is None:
            try:
                with gzip.open(KB_FILE, 'rt', encoding='utf-8') as fh:
                    kb = json.load(fh)
                by_college = {}
                for choice, name in kb.get('courses', {}).items():
                    code = choice[:5] if choice[:5] in kb['colleges'] else choice[:4].zfill(5)
                    by_college.setdefault(code, []).append((choice, name))
                _kb_cache["by_college"] = by_college
                _kb_cache["kb"] = kb
            except Exception as exc:
                print(f"[local_advisor] cutoff knowledge base not available ({exc}). "
                      f"Run: python scripts/build_chatbot_kb.py")
                _kb_cache["kb"] = {}
    return _kb_cache["kb"] or None


def _kb_code(col):
    """Map a scraped institute record to the 5-digit code used in the CAP cutoff PDFs."""
    kb = _kb()
    if not kb:
        return None
    code = col["code"].zfill(5)
    return code if code in kb["colleges"] else None


def _branch_terms(query):
    q = query.lower()
    terms = []
    for pat, term in _BRANCH_MAP:
        if re.search(pat, q) and term not in terms:
            terms.append(term)
    return terms


def _category_gender(query):
    toks = _tok(query)
    cat = next((_CATEGORY_WORDS[t] for t in toks if t in _CATEGORY_WORDS and not (t == 'st' and 'tfws' in toks)), None)
    gender = 'L' if re.search(r'\b(girl|girls|female|ladies|lady|woman|women)\b', query.lower()) else 'G'
    return cat, gender


def _find_percentile(query):
    q = query.lower()
    m = (re.search(r'(\d{2,3}(?:\.\d+)?)\s*(?:%ile|percentile|percentiles|percent|%|pr\b)', q)
         or re.search(r'percentile\s*(?:of|is|was|:)?\s*(\d{2,3}(?:\.\d+)?)', q))
    if m:
        v = float(m.group(1))
        if 0 < v <= 100:
            return v
    return None


def _course_cells(choice, cat, gender, rounds=('1', '2', '3', '4')):
    """{pool: {round: (seat_code, rank, pct)}} for the category, using the G/L seat column the student needs."""
    kb = _kb()
    out = {}
    codes = [cat] if cat in ('EWS', 'TFWS') else [f"{gender}{cat}{sfx}" for sfx in 'SHO']
    for r in rounds:
        pools = kb['rounds'].get(r, {}).get(choice, {})
        for pool, seats in pools.items():
            for code in codes:
                if code in seats:
                    rank, pct = seats[code]
                    out.setdefault(pool, {})[r] = (code, rank, pct)
    return out


def _fmt_cells(cells):
    lines = []
    for pool in ('SL', 'HH', 'OO', 'HO', 'OH'):
        if pool not in cells:
            continue
        per = cells[pool]
        seq = " | ".join(f"R{r} {per[r][2]:.2f}" for r in sorted(per))
        last = per[max(per)]
        lines.append(f"- {_POOL_LABEL[pool]}: {seq} percentile (latest rank {last[1]:,}, seat {last[0]})")
    return lines


def _cutoff_text(col, query, user_pct=None):
    """Branch-wise cutoffs for one college from the CAP 2025-26 lists."""
    kb = _kb()
    code = _kb_code(col)
    if not kb or not code:
        return None
    courses = _cache_courses(code)
    if not courses:
        return None
    terms = _branch_terms(query)
    cat, gender = _category_gender(query)
    cat_used = cat or 'OPEN'
    if terms:
        picked = [(ch, nm) for ch, nm in courses if any(t in nm.lower() for t in terms)]
    else:
        picked = list(courses)
    if not picked:
        names = ", ".join(sorted({nm for _, nm in courses})[:12])
        return (f"**{col['name']}** has no matching branch in the 2025-26 CAP list. Branches it offers: {names}.")

    label = f"{_CATEGORY_LABEL[cat_used]}{' (ladies)' if gender == 'L' and cat_used not in ('EWS', 'TFWS') else ''}"
    head = f"**{col['name']}**: CAP 2025-26 cutoffs for **{label}** category (percentile; higher = tougher)"
    body = []
    if len(picked) > 4:
        rows = []
        for ch, nm in picked:
            cells = _course_cells(ch, cat_used, gender)
            pref = cells.get('SL') or next(iter(cells.values()), None)
            if pref:
                last = pref[max(pref)]
                rows.append((last[2], nm, last[1], max(pref)))
        if not rows:
            return head + f"\nNo {label} cutoffs were published for this college."
        rows.sort(reverse=True)
        body = [f"- {nm}: {pct:.2f} (CAP round {r}, rank {rank:,})" for pct, nm, rank, r in rows[:12]]
        body.append("Name a branch (e.g. \"computer\" or \"mechanical\") to see all rounds and seat types.")
    else:
        for ch, nm in picked:
            cells = _course_cells(ch, cat_used, gender)
            body.append(f"**{nm}**")
            lines = _fmt_cells(cells)
            body += lines or [f"- No {label} cutoff was published for this branch."]
            if user_pct is not None and cells:
                pref = cells.get('SL') or next(iter(cells.values()))
                best = max(v[2] for v in pref.values())
                worst = min(v[2] for v in pref.values())
                if user_pct >= best:
                    body.append(f"- Your {user_pct:g} percentile is above every round's cutoff here, so this looks reachable.")
                elif user_pct >= worst:
                    body.append(f"- Your {user_pct:g} percentile is within range of the later-round cutoffs, so it is possible but not certain.")
                else:
                    body.append(f"- Your {user_pct:g} percentile is below the cutoffs here, so this would be ambitious.")
    note = "\nThese are last year's closing cutoffs, so use them as a guide, not a guarantee."
    return head + "\n" + "\n".join(body) + note


def _cache_courses(code):
    _kb()
    return sorted(_kb_cache["by_college"].get(code, []), key=lambda x: x[1])


def _branches_text(col):
    code = _kb_code(col)
    courses = _cache_courses(code) if code else []
    if not courses:
        return None
    names = sorted({nm for _, nm in courses})
    return f"**{col['name']}** has {len(names)} branches in the CAP 2025-26 list:\n" + "\n".join(f"- {n}" for n in names)


def _dsy_kb_code(col):
    """Map an institute record to its DSY CAP code (handles 4/5-digit and leading-1 autonomous codes like 06006 -> 16006)."""
    kb = _kb()
    if not kb:
        return None
    dsy_map = kb.get('dsy', {})
    raw = str(col.get("code") or "").strip()
    c5 = raw.zfill(5)
    if c5 in dsy_map:
        return c5
    c4 = c5[-4:]
    alt = f"1{c4}"
    if alt in dsy_map:
        return alt
    return None


def _dsy_text(col, query):
    """Direct Second Year (diploma) cutoffs. The DSY list only contains seat types that had allotments."""
    kb = _kb()
    code = _dsy_kb_code(col) if kb else None
    data = (kb or {}).get('dsy', {}).get(code or '', {})
    if not data:
        return None
    terms = _branch_terms(query)
    cat, gender = _category_gender(query)
    dsy_name = {'NT1': 'NTB', 'NT2': 'NTC', 'NT3': 'NTD'}
    want = dsy_name.get(cat, cat) if cat else None
    lines = []
    for course, seats in sorted(data.items()):
        if terms and not any(t in course.lower() for t in terms):
            continue
        rows = []
        for seat, (rank, score) in seats.items():
            base = seat.upper()
            if base[:1] in ('G', 'L') and base[1:] not in ('',):
                base = base[1:]
            rows.append((seat, base, rank, score))
        if want:
            picked = [r for r in rows if r[1] == want and (r[0][:1] in (gender, want[:1]) or True)]
            picked = sorted(picked, key=lambda r: 0 if r[0].upper().startswith(gender) else 1)[:1]
        else:
            picked = sorted(rows, key=lambda r: (r[1] != 'OPEN', r[0]))[:3]
        if not picked:
            have = ", ".join(sorted({r[0] for r in rows})[:6])
            lines.append(f"- {course}: no {_CATEGORY_LABEL.get(cat, 'matching')} entry in the DSY list (seat types listed: {have})")
        for seat, _, rank, score in picked:
            rtxt = f"rank {rank:,}" if isinstance(rank, int) else f"rank {rank}"
            lines.append(f"- {course} ({seat}): score {score}, {rtxt}")
    if not lines:
        return None
    return (f"**{col['name']}**: Direct Second Year (DSY) CAP round 2 cutoffs"
            + (f", {_CATEGORY_LABEL[cat]} category" if cat else "") + ":\n" + "\n".join(lines[:12])
            + "\nDSY merit is based on diploma marks, and only seat types with allotments are listed.")


def _predict(query, user_pct):
    """Which colleges/branches a student can aim for, from the CAP 2025-26 cutoffs."""
    kb = _kb()
    colleges = _load()
    if not kb or not colleges:
        return None
    cat, gender = _category_gender(query)
    cat = cat or 'OPEN'
    terms = _branch_terms(query)
    districts, regions = _find_places(query)
    filters = _status_filters(query)
    by_code = {c["code"].zfill(5): c for c in colleges}

    likely, possible, reach = [], [], []
    for code, courses in _cache_courses_all():
        col = by_code.get(code)
        if col is None:
            continue
        if districts and col['district'].lower() not in districts:
            continue
        if regions and col['region'].lower() not in regions:
            continue
        if not all(f(col) for f in filters):
            continue
        for ch, nm in courses:
            if terms and not any(t in nm.lower() for t in terms):
                continue
            cells = _course_cells(ch, cat, gender)
            pref = cells.get('SL') or cells.get('HH')
            if not pref:
                continue
            hi = max(v[2] for v in pref.values())
            lo = min(v[2] for v in pref.values())
            item = (hi, col['name'], nm, col['district'], col)
            if user_pct >= hi:
                likely.append(item)
            elif user_pct >= lo:
                possible.append(item)
            elif user_pct >= hi - 2.5:
                reach.append(item)
    if not (likely or possible or reach):
        return {"kind": "predictor", "text": f"I couldn't find {_CATEGORY_LABEL[cat]}-category seats near {user_pct:g} percentile with those filters. Try a different branch or place."}

    picked_cols = []
    seen_codes = set()

    def fmt(items, n, label):
        items = sorted(items, key=lambda x: -x[0])[:n]
        for _, _, _, _, cobj in items:
            cc = str(cobj.get("code") or "")
            if cc and cc not in seen_codes and len(picked_cols) < 8:
                seen_codes.add(cc)
                picked_cols.append({
                    "name": cobj["name"],
                    "code": cc,
                    "district": cobj.get("district") or "",
                    "intake": cobj.get("intake") or 0,
                })
        return [f"- {c} | {b} ({d}): cutoff {hi:.2f}" for hi, c, b, d, _ in items] if items else []

    where = ', '.join(x.title() for x in (districts or regions)) or 'Maharashtra'
    out = [f"**Options for {user_pct:g} percentile, {_CATEGORY_LABEL[cat]} category, {where}** (CAP 2025-26 State Level cutoffs):"]
    for title, items, n in (("Likely (you are above all rounds' cutoffs)", likely, 8),
                            ("Possible (within later-round cutoffs)", possible, 5),
                            ("Ambitious (slightly above your percentile)", reach, 4)):
        lines = fmt(items, n, title)
        if lines:
            out.append(f"{title}:")
            out += lines
    out.append("\nSelect a college below to view its Info, 1st Year Cutoff, and DSY Cutoff tabs, or tell me a branch/district to narrow it down.")
    res = {"kind": "predictor", "text": "\n".join(out)}
    if picked_cols:
        res["college_choices"] = picked_cols
    return res


def _cache_courses_all():
    _kb()
    return list(_kb_cache["by_college"].items())


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
_INTENT_CUTOFF = re.compile(r'cut ?off|closing|percentile|%ile|rank|chance|admission|get admission|can i get|eligible', re.I)


_PANEL_CAT_ORDER = ['OPEN', 'OBC', 'EWS', 'SEBC', 'SC', 'ST', 'TFWS', 'VJ', 'NT1', 'NT2', 'NT3']


def _normalize_dsy_cat(seat_code):
    s = str(seat_code or '').strip().upper()
    if s in ('EWS', 'TFWS', 'ORPHAN'):
        return s
    if s == 'OBC-NCL':
        return 'OBC'
    if s.startswith(('G', 'L')) and len(s) > 1:
        s = s[1:]
    if s in ('OPEN', 'OBC', 'EWS', 'SC', 'ST', 'VJ', 'SEBC', 'TFWS'):
        return s
    return {
        'NTB': 'NT1', 'NT-B': 'NT1',
        'NTC': 'NT2', 'NT-C': 'NT2',
        'NTD': 'NT3', 'NT-D': 'NT3',
        'VJDT': 'VJ', 'DT': 'VJ', 'VJNT': 'VJ',
    }.get(s, s or 'OTHER')


def build_college_panel(col, query=""):
    """Build structured overview, FE CAP cutoffs, DSY cutoffs, and branch/fee details for interactive chat tabs."""
    kb = _kb() or {}
    q = (query or '').lower()
    terms = _branch_terms(query)
    req_cat, gender = _category_gender(query)
    default_cat = req_cat or 'OPEN'

    asks_cutoff = bool(_INTENT_CUTOFF.search(q))
    asks_branches = bool(re.search(r'\b(branches|branch list|courses|streams|offer|offers|programs?)\b', q))
    asks_dsy = bool(re.search(r'\b(dsy|direct second year|diploma)\b', q))
    asks_extra = bool(re.search(r'\b(fees?|hostel|placements?|package|salary|contact|website|phone)\b', q))

    if asks_dsy:
        default_tab = 'dsy'
    elif (asks_cutoff or terms) and not asks_branches:
        default_tab = 'fe'
    elif asks_branches or asks_extra:
        default_tab = 'branches'
    else:
        default_tab = 'overview'

    fe_code = _kb_code(col)
    dsy_code = _dsy_kb_code(col)
    kb_courses = _cache_courses(fe_code) if fe_code else []

    # 1. Database details (website, contacts, fees, placements, DB cutoffs if imported)
    db_details = None
    try:
        inst = db.get_institute_by_any_code(col["code"], published_only=True)
        if inst:
            db_details = db.get_institute_details(inst.get("id"), published_only=True)
    except Exception:
        db_details = None

    website = (db_details or {}).get("institute", {}).get("website") or col.get("website") or ""
    contacts = [
        {"type": c.get("contact_type") or "Contact", "value": c.get("contact_value")}
        for c in ((db_details or {}).get("contacts") or [])[:4] if c.get("contact_value")
    ]
    placements = [
        {"year": p.get("academic_year") or "", "metric": p.get("metric_type") or "package", "amount": _fmt_money(p.get("amount"))}
        for p in ((db_details or {}).get("placement_stats") or [])[:4]
    ]
    fees = []
    seen_fees = set()
    for cr in ((db_details or {}).get("courses") or []):
        for f in (cr.get("fees") or [])[:2]:
            fk = (cr.get("course_name"), f.get("fee_component"), f.get("amount"))
            if fk not in seen_fees:
                seen_fees.add(fk)
                fees.append({
                    "course": cr.get("course_name") or cr.get("branch") or "B.Tech",
                    "component": f.get("fee_component") or "total",
                    "amount": _fmt_money(f.get("amount")),
                    "year": f.get("academic_year") or ""
                })

    # 2. First Year (FE) Cutoffs grouped by category
    fe_cutoffs = {}
    if kb_courses and kb.get("rounds"):
        for cat in _PANEL_CAT_ORDER:
            cat_rows = []
            for ch, nm in kb_courses:
                cells = _course_cells(ch, cat, gender)
                pref = cells.get('SL') or cells.get('HH') or next(iter(cells.values()), None)
                if not pref:
                    continue
                latest_round = max(pref)
                latest_code, latest_rank, latest_pct = pref[latest_round]
                pool_key = 'SL' if 'SL' in cells else ('HH' if 'HH' in cells else next(iter(cells)))
                cat_rows.append({
                    "branch": nm,
                    "choice_code": ch,
                    "r1": round(pref['1'][2], 2) if '1' in pref else None,
                    "r2": round(pref['2'][2], 2) if '2' in pref else None,
                    "r3": round(pref['3'][2], 2) if '3' in pref else None,
                    "r4": round(pref['4'][2], 2) if '4' in pref else None,
                    "latest_round": f"R{latest_round}",
                    "latest_pct": round(latest_pct, 2),
                    "latest_rank": latest_rank,
                    "seat_pool": _POOL_LABEL.get(pool_key, pool_key),
                    "seat_code": latest_code,
                })
            if cat_rows:
                cat_rows.sort(key=lambda x: -(x["latest_pct"] or 0))
                fe_cutoffs[cat] = cat_rows

    # Merge any verified DB First-Year cutoffs if KB has none
    if not fe_cutoffs and db_details:
        for cr in db_details.get("courses", []):
            if (cr.get("admission_route") or "BTECH_FIRST_YEAR") != "BTECH_FIRST_YEAR":
                continue
            for x in (cr.get("cutoffs") or []):
                c_key = str(x.get("category") or "OPEN").upper()
                val = x.get("cutoff_value")
                try:
                    val_f = round(float(val), 2) if val is not None else None
                except (TypeError, ValueError):
                    val_f = None
                fe_cutoffs.setdefault(c_key, []).append({
                    "branch": cr.get("course_name") or cr.get("branch") or "",
                    "choice_code": cr.get("choice_code") or "",
                    "r1": val_f if x.get("cap_round") == 1 else None,
                    "r2": val_f if x.get("cap_round") == 2 else None,
                    "r3": val_f if x.get("cap_round") == 3 else None,
                    "r4": val_f if x.get("cap_round") == 4 else None,
                    "latest_round": f"R{x.get('cap_round') or 1}",
                    "latest_pct": val_f,
                    "latest_rank": x.get("rank") or x.get("merit_number"),
                    "seat_pool": x.get("seat_pool") or "MH",
                    "seat_code": x.get("seat_type_code") or c_key,
                })

    fe_categories = list(fe_cutoffs.keys())
    if default_cat not in fe_cutoffs and fe_categories:
        fe_default_cat = fe_categories[0]
    else:
        fe_default_cat = default_cat

    # 3. Direct Second Year (DSY) Cutoffs grouped by category
    dsy_cutoffs = {}
    dsy_seen = set()
    raw_dsy_kb = (kb.get("dsy") or {}).get(dsy_code or "", {})
    for course_name, seats in sorted(raw_dsy_kb.items()):
        for seat_code, pair in sorted(seats.items()):
            rank_v, score_v = pair if isinstance(pair, (list, tuple)) and len(pair) >= 2 else (None, None)
            cat_code = _normalize_dsy_cat(seat_code)
            key = (course_name.lower(), str(seat_code).upper(), "CAP Round II")
            if key in dsy_seen:
                continue
            dsy_seen.add(key)
            dsy_cutoffs.setdefault(cat_code, []).append({
                "branch": course_name,
                "seat_code": seat_code,
                "round": "CAP Round II",
                "academic_year": "2026-27",
                "marks": score_v,
                "rank": rank_v,
            })

    # Enrich with DSY 2026-27 CAP Round I & II archive records matching this college
    c_raw = str(col.get("code") or "").strip().lstrip("0")
    c_alt = f"1{str(col.get('code') or '').strip().zfill(4)}".lstrip("0")
    try:
        for r in db._load_dsy_cutoffs_archive():
            rc = str(r.get("college_code") or "").strip().lstrip("0")
            if rc not in (c_raw, c_alt):
                continue
            b_name = r.get("branch_name") or r.get("branch_code") or ""
            seat = r.get("seat_type_code") or r.get("category") or "OPEN"
            cat_code = _normalize_dsy_cat(r.get("category") or seat)
            rnd = r.get("round") or "CAP Round I"
            key = (b_name.lower(), str(seat).upper(), rnd)
            if key in dsy_seen:
                continue
            dsy_seen.add(key)
            dsy_cutoffs.setdefault(cat_code, []).append({
                "branch": b_name,
                "seat_code": seat,
                "round": rnd,
                "academic_year": r.get("academic_year") or "2026-27",
                "marks": r.get("cutoff_value"),
                "rank": r.get("closing_rank") or r.get("rank"),
            })
    except Exception:
        pass

    ordered_dsy = {}
    for c_key in _PANEL_CAT_ORDER + [k for k in dsy_cutoffs if k not in _PANEL_CAT_ORDER]:
        if c_key in dsy_cutoffs:
            dsy_cutoffs[c_key].sort(key=lambda x: (x["rank"] if isinstance(x["rank"], (int, float)) else 999999, x["branch"]))
            ordered_dsy[c_key] = dsy_cutoffs[c_key]
    dsy_categories = list(ordered_dsy.keys())
    dsy_default_cat = default_cat if default_cat in ordered_dsy else (dsy_categories[0] if dsy_categories else 'OPEN')

    # 4. Branches list
    branches = sorted({nm for _, nm in kb_courses}) if kb_courses else sorted({
        cr.get("course_name") or cr.get("branch")
        for cr in ((db_details or {}).get("courses") or [])
        if (cr.get("course_name") or cr.get("branch"))
    })

    return {
        "code": str(col.get("code") or ""),
        "kb_code": fe_code or str(col.get("code") or "").zfill(5),
        "dsy_code": dsy_code or "",
        "name": col["name"],
        "address": col.get("address") or "",
        "district": col.get("district") or "",
        "region": col.get("region") or "",
        "status": col.get("status") or "",
        "minority": col.get("minority") or "",
        "university": col.get("university") or "",
        "intake": col.get("intake") or 0,
        "website": website,
        "contacts": contacts,
        "fees": fees[:8],
        "placements": placements,
        "branches": branches,
        "default_tab": default_tab,
        "fe_default_category": fe_default_cat,
        "fe_categories": fe_categories,
        "fe_cutoffs": fe_cutoffs,
        "dsy_default_category": dsy_default_cat,
        "dsy_categories": dsy_categories,
        "dsy_cutoffs": ordered_dsy,
    }


def _history_college_followup(query, history):
    """Resolve the last discussed college from chat history when a follow-up omits the college name."""
    if not history or not isinstance(history, list):
        return []
    q = (query or '').lower()
    is_followup = bool(
        _INTENT_CUTOFF.search(q)
        or _branch_terms(query)
        or _category_gender(query)[0]
        or re.search(r'\b(dsy|direct second year|diploma|branches|branch list|courses|streams|fees?|hostel|placements?|package|salary|website|contact|details|info)\b', q)
    )
    if not is_followup:
        return []
    colleges = _load()
    if not colleges:
        return []
    by_code = {str(c.get("code") or "").strip().lstrip("0"): c for c in colleges}
    for turn in reversed(history[-8:]):
        if not isinstance(turn, dict):
            continue
        content = str(turn.get("content") or "").strip()
        if not content:
            continue
        m_code = re.search(r'\bcode\s+(\d{4,5})\b', content, re.I)
        if m_code:
            hit = by_code.get(m_code.group(1).lstrip("0"))
            if hit:
                return [hit]
        prev_found, _ = _find_colleges(content)
        if 1 <= len(prev_found) <= 3:
            return [prev_found[0]]
    return []


def college_widgets_for_query(query, history=None):
    """Return interactive college panels/choices for a chatbot query even when AI mode handles text."""
    res = answer(query, history=history)
    if not res:
        return {}
    out = {}
    if res.get("college_panels"):
        out["college_panels"] = res["college_panels"]
    if res.get("college_choices"):
        out["college_choices"] = res["college_choices"]
    return out


def answer(query, history=None):
    """Return {"text": str, "kind": str, ...} or None if this question isn't something we can answer locally."""
    colleges = _load()
    q = query.lower()

    if _GREETING.match(query):
        return {"kind": "greeting", "text": "Hi! I'm the CollegeHub Advisor. Ask me about any engineering college in Maharashtra: branches, cutoffs, seats, location, or how CAP admissions work. You can also tell me your percentile to see which colleges you can aim for."}

    user_pct = _find_percentile(query)
    asks_cutoff = bool(_INTENT_CUTOFF.search(q))
    asks_branches = bool(re.search(r'\b(branches|branch list|courses|streams|offer|offers|programs?)\b', q))
    asks_dsy = bool(re.search(r'\b(dsy|direct second year|diploma)\b', q))
    want_cutoff = any(w in q for w in ('cutoff', 'cut off', 'cutoffs', 'closing'))

    found = []
    if colleges:
        found, _ = _find_colleges(query)
        if not found and history and user_pct is None:
            found = _history_college_followup(query, history)

    # 1) a specific college
    if found:
        if len(found) > 3:
            pool = sorted(found, key=lambda c: -(c.get("intake") or 0))[:8]
            return {
                "kind": "institute",
                "text": f"I found {len(found)} colleges that match. Select a college below to view its details, First-Year cutoffs, and DSY cutoffs:\n" + _list_colleges(found, 8),
                "college_choices": [
                    {
                        "name": c["name"],
                        "code": str(c.get("code") or ""),
                        "district": c.get("district") or "",
                        "intake": c.get("intake") or 0,
                    }
                    for c in pool
                ],
            }
        parts = []
        panels = []
        for c in found:
            panels.append(build_college_panel(c, query))
            text = None
            if asks_dsy:
                text = _dsy_text(c, query) or f"Direct Second Year (DSY) summary for **{c['name']}** is loaded in the DSY Cutoffs tab below."
                parts.append(text)
                continue
            if text is None and (asks_cutoff or _branch_terms(query)) and not asks_branches:
                text = _cutoff_text(c, query, user_pct)
            if text is None and asks_branches:
                text = _branches_text(c)
            if text is None:
                text = _college_card(c, want_cutoff, _branch_terms(query))
            parts.append(text)
        kind = 'cutoff' if any('cutoffs' in t for t in parts) else 'institute'
        if re.search(r'\b(fees?|hostel|placements?|package|salary|nirf|ranking|website|phone|contact|email|facilit\w+|faculty|campus)\b', q) \
                and not any('More details in CollegeHub' in t for t in parts):
            parts.append("I don't have verified fee, hostel, placement or contact details for this college in CollegeHub yet. "
                         "Please check the college's official website or admission office for those.")
        return {"kind": kind, "text": "\n\n".join(parts), "college_panels": panels}

    # 2) "which colleges can I get with N percentile"
    if user_pct is not None:
        pred = _predict(query, user_pct)
        if pred:
            return pred

    # 3) districts / regions / universities
    if colleges:
        districts, regions = _find_places(query)
        uni_hit = None
        for key, label in list(_cache["universities"].items()) + [(a, _UNI_ALIASES[a]) for a in _UNI_ALIASES]:
            real = _cache["universities"].get(label, _cache["universities"].get(key))
            if real:
                words = _tok(key)
                acr = _initials([w for w in words if w not in {'of', 'the'}])
                if (len(acr) >= 4 and re.search(r'\b' + acr + r'\b', q)) or (' ' + key.split(',')[0] + ' ') in (' ' + q + ' ') or (len(key) <= 3 and re.search(r'\b' + key + r'\b colleges?', q)):
                    uni_hit = real
                    break
        asks_list = bool(re.search(r'\b(colleges?|institutes?|list|which|top|best|options|available|how many|number)\b', q))
        if (districts or regions or uni_hit) and asks_list:
            filters = _status_filters(query)
            pool = colleges
            if districts:
                pool = [c for c in pool if c['district'].lower() in districts]
            if regions:
                pool = [c for c in pool if c['region'].lower() in regions]
            if uni_hit:
                pool = [c for c in pool if c['university'] == uni_hit]
            for f in filters:
                pool = [c for c in pool if f(c)]
            where = ', '.join(x.title() for x in (districts or regions)) or (uni_hit or 'Maharashtra')
            if not pool:
                return {"kind": "district", "text": f"I couldn't find engineering colleges in the CAP list for **{where}** matching that filter."}
            govt = sum(1 for c in pool if c['status'].lower().startswith(('government', 'university')))
            seats = sum(int(c['intake'] or 0) for c in pool)
            head = f"**{len(pool)} engineering {'college' if len(pool) == 1 else 'colleges'}** found for {where} ({govt} government/university, about {seats:,} total seats)."
            body = "Largest by seat intake (select one below for Info, 1st Year & DSY Cutoffs):\n" + _list_colleges(pool, 8)
            tail = ("\n\nI don't hold official quality rankings, so this list is sorted by seats. "
                    "Tell me your percentile and category and I'll show which of these you can aim for.") if re.search(r'\b(top|best)\b', q) else ""
            top_choices = sorted(pool, key=lambda c: -(c.get("intake") or 0))[:8]
            return {
                "kind": "district",
                "text": head + "\n" + body + tail,
                "college_choices": [
                    {
                        "name": c["name"],
                        "code": str(c.get("code") or ""),
                        "district": c.get("district") or "",
                        "intake": c.get("intake") or 0,
                    }
                    for c in top_choices
                ],
            }

        if re.search(r'how many .*(college|institute)|number of .*(college|institute)', q) and 'maharashtra' in q:
            by_region = {}
            for c in colleges:
                by_region[c['region'] or 'Other'] = by_region.get(c['region'] or 'Other', 0) + 1
            reg = ', '.join(f"{k}: {v}" for k, v in sorted(by_region.items(), key=lambda x: -x[1]))
            return {"kind": "overview", "text": f"The CAP institute list in CollegeHub has **{len(colleges)} engineering institutes** across Maharashtra.\nBy CAP region: {reg}."}

    # 4) general admissions knowledge
    primer = _primer_answer(query)
    if primer:
        return {"kind": "general", "text": primer}

    return None


def context_for_ai(query):
    """Facts from the CAP data to give the AI model as verified context (used when an API key exists)."""
    res = answer(query)
    if res and res["kind"] in ("institute", "district", "overview", "cutoff", "predictor"):
        return res["text"]
    return ""
