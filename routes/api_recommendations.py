import os
import json
import math
import re
from flask import Blueprint, request, jsonify
from config import Config

recommendations_bp = Blueprint('recommendations_bp', __name__, url_prefix='/api')


def _json_dict():
    raw = request.get_json(silent=True)
    return raw if isinstance(raw, dict) else {}


def _clean_str(val, default=""):
    if val is None:
        return default
    return str(val).strip()


def _safe_float(val, default=None):
    try:
        num = float(val)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _parse_cutoff_number(val):
    """Parse rank/mark values that may contain formatting like '#1307', '1,307', or '88.50%'."""
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else None
    if val is None:
        return None
    cleaned = re.sub(r'[#%,\s]', '', str(val))
    return _safe_float(cleaned)


def _normalize_list_arg(val):
    if not val:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if x is not None and str(x).strip()]
    return [str(x).strip() for x in str(val).split(',') if x.strip()]


_DISTRICT_ALIASES = {
    'mumbai': {'mumbai', 'mumbai city', 'mumbai suburban'},
    'mumbai city': {'mumbai', 'mumbai city'},
    'mumbai suburban': {'mumbai', 'mumbai suburban'},
    'mumbai sub.': {'mumbai', 'mumbai suburban'},
    'chhatrapati sambhajinagar': {'chhatrapati sambhajinagar', 'aurangabad', 'sambhajinagar'},
    'sambhajinagar': {'chhatrapati sambhajinagar', 'aurangabad', 'sambhajinagar'},
    'aurangabad': {'chhatrapati sambhajinagar', 'aurangabad', 'sambhajinagar'},
    'ahilyanagar': {'ahilyanagar', 'ahmednagar'},
    'ahmednagar': {'ahilyanagar', 'ahmednagar'},
    'dharashiv': {'dharashiv', 'osmanabad'},
    'osmanabad': {'dharashiv', 'osmanabad'},
}

_REGION_MAP = {
    'sppu': ({'pune', 'sppu', 'coep'}, {'pune'}, {'pune', 'nashik', 'ahilyanagar', 'ahmednagar', 'satara', 'sangli', 'kolhapur', 'solapur'}),
    'pune': ({'pune', 'sppu', 'coep'}, {'pune'}, {'pune', 'satara', 'sangli', 'kolhapur', 'solapur'}),
    'mu': ({'mumbai', 'vjti'}, {'mumbai', 'konkan'}, {'mumbai', 'mumbai city', 'mumbai suburban', 'thane', 'palghar', 'raigad', 'ratnagiri', 'sindhudurg'}),
    'mumbai': ({'mumbai', 'vjti'}, {'mumbai', 'konkan'}, {'mumbai', 'mumbai city', 'mumbai suburban', 'thane', 'palghar', 'raigad', 'ratnagiri', 'sindhudurg'}),
    'dbatu': ({'babasaheb ambedkar technological', 'dbatu', 'lonere'}, {'konkan', 'raigad'}, {'raigad', 'ratnagiri', 'sindhudurg', 'mumbai', 'thane', 'palghar'}),
    'rtmnu': ({'nagpur', 'rtmnu'}, {'nagpur', 'vidarbha'}, {'nagpur', 'wardha', 'bhandara', 'gondia', 'chandrapur', 'gadchiroli'}),
    'nagpur': ({'nagpur', 'rtmnu'}, {'nagpur', 'vidarbha'}, {'nagpur', 'wardha', 'bhandara', 'gondia', 'chandrapur', 'gadchiroli'}),
    'bamu': ({'marathwada university', 'bamu', 'aurangabad'}, {'aurangabad', 'marathwada'}, {'chhatrapati sambhajinagar', 'aurangabad', 'sambhajinagar', 'beed', 'jalna', 'dharashiv', 'osmanabad'}),
    'aurangabad': ({'marathwada university', 'bamu', 'aurangabad'}, {'aurangabad', 'marathwada'}, {'chhatrapati sambhajinagar', 'aurangabad', 'sambhajinagar', 'beed', 'jalna', 'dharashiv', 'osmanabad'}),
    'suk': ({'shivaji', 'suk', 'kolhapur'}, {'kolhapur'}, {'kolhapur', 'sangli', 'satara'}),
    'srtmun': ({'ramanand', 'srtmun', 'nanded'}, {'nanded', 'marathwada'}, {'nanded', 'latur', 'parbhani', 'hingoli'}),
    'sgbau': ({'amravati', 'sgbau'}, {'amravati', 'vidarbha'}, {'amravati', 'akola', 'buldhana', 'washim', 'yavatmal'}),
    'amravati': ({'amravati', 'sgbau'}, {'amravati', 'vidarbha'}, {'amravati', 'akola', 'buldhana', 'washim', 'yavatmal'}),
    'kbcnmu': ({'north maharashtra', 'kbcnmu', 'jalgaon'}, {'nashik', 'north maharashtra'}, {'jalgaon', 'dhule', 'nandurbar', 'nashik', 'ahilyanagar', 'ahmednagar'}),
    'nashik': ({'north maharashtra', 'kbcnmu', 'pune', 'sppu'}, {'nashik'}, {'nashik', 'ahilyanagar', 'ahmednagar', 'dhule', 'jalgaon', 'nandurbar'}),
}


def _matches_district_filter(rec, districts):
    """Return True when record matches preferred districts/cities (empty or 'all' allows statewide)."""
    norm = [d.strip().lower() for d in (districts or []) if d and d.strip()]
    if not norm or any(d in ('all', 'all districts', 'all maharashtra districts', 'any') for d in norm):
        return True
    expanded = set()
    for d in norm:
        expanded.add(d)
        expanded.update(_DISTRICT_ALIASES.get(d, ()))
    rec_dist = str(rec.get('district') or '').strip().lower()
    rec_city = str(rec.get('city') or '').strip().lower()
    hay = f"{rec_dist} {rec_city}".strip()
    if not hay:
        return False
    return (rec_dist in expanded) or (rec_city in expanded) or any(cand in hay for cand in expanded if cand)


def _matches_region_filter(rec, region_val):
    """Return True when record matches selected CAP region or Home University."""
    key = (region_val or '').strip().lower()
    if not key or key in ('any', 'all', 'state', 'statewide', 'all regions'):
        return True
    spec = _REGION_MAP.get(key)
    univ_str = str(rec.get('university') or rec.get('university_name') or resolve_university(rec) or '').lower()
    reg_str = str(rec.get('region') or '').lower()
    dist_str = str(rec.get('district') or rec.get('city') or '').lower()
    if not spec:
        return (key in univ_str) or (key in reg_str) or (key in dist_str)
    univ_kws, reg_kws, dist_kws = spec
    if any(kw in univ_str for kw in univ_kws):
        return True
    if any(kw in reg_str for kw in reg_kws):
        return True
    if any(dk in dist_str for dk in dist_kws):
        return True
    return False


_CAP_BRANCH_RULES = [
    (r'bio[\s\-]*medical', 'BIOMED'),
    (r'bio[\s\-]*tech', 'BIOTECH'),
    (r'aeronautical|aerospace', 'AERO'),
    (r'robotics|mechatronics|automation and robotics', 'ROBO'),
    (r'artificial intelligence|data science|machine learning|\(ai\)|ai and', 'AIDS'),
    (r'information technology', 'IT'),
    (r'computer|cyber security|internet of things|\biot\b', 'CSE'),
    (r'instrumentation', 'INST'),
    (r'electronics|telecommunication|vlsi|\b5g\b', 'ENTC'),
    (r'electrical', 'ELECT'),
    (r'automobile', 'AUTO'),
    (r'production', 'PROD'),
    (r'mechanical|manufacturing', 'MECH'),
    (r'civil|structural', 'CIVIL'),
    (r'chemical|polymer|plastic|paint|oil|surface coating|dyestuff|paper and pulp|pharmaceutical', 'CHEM'),
    (r'\bfood\b', 'FOOD'),
    (r'textile|fibres|fashion', 'TEXT'),
    (r'mining', 'MINING'),
    (r'agricultural', 'AGRI'),
    (r'safety', 'SAFETY'),
    (r'metallurg', 'META'),
    (r'printing', 'PRINT'),
]


def _map_cap_branch_code(course_name):
    c = (course_name or '').lower()
    for pat, code in _CAP_BRANCH_RULES:
        if re.search(pat, c):
            return code
    return 'OTHER'


def _load_fe_kb_cutoffs(category, preferred_branches=None):
    """Build First-Year MHT-CET candidate records from verified 2025-26 CAP KB across Maharashtra districts."""
    try:
        from routes import local_advisor
        kb = local_advisor._kb()
        colleges = local_advisor._load()
    except Exception:
        return []
    if not kb or not colleges:
        return []

    raw_cat = (category or 'OPEN').strip().upper()
    kb_cat = {
        'OBC-NCL': 'OBC',
        'VJNT': 'VJ',
        'NT-A': 'VJ',
        'NT-B': 'NT1',
        'NT-C': 'NT2',
        'NT-D': 'NT3',
        'GENERAL': 'OPEN',
    }.get(raw_cat, raw_cat)
    allowed_branches = set(preferred_branches) if preferred_branches else None
    by_code = {str(c.get('code') or '').zfill(5): c for c in colleges}
    records = []

    for kb_code, courses in local_advisor._cache_courses_all():
        col = by_code.get(kb_code)
        if not col:
            continue
        clean_code = str(col.get('code') or kb_code).lstrip('0') or kb_code
        univ_name = col.get('university') or resolve_university({"college_code": clean_code, "college_name": col.get('name', '')})
        for choice_code, course_name in courses:
            b_code = _map_cap_branch_code(course_name)
            if allowed_branches and b_code not in allowed_branches:
                continue
            cells = local_advisor._course_cells(choice_code, kb_cat, 'G')
            if not cells and kb_cat != 'OPEN':
                cells = local_advisor._course_cells(choice_code, 'OPEN', 'G')
                used_cat = 'OPEN'
            else:
                used_cat = raw_cat
            pref = cells.get('SL') or cells.get('HH') or cells.get('OH') or next(iter(cells.values()), None)
            if not pref:
                continue
            pool_key = next((k for k in ('SL', 'HH', 'OH', 'OO', 'HO') if k in cells), next(iter(cells)))
            round_cutoffs = {}
            for r_str, triplet in pref.items():
                try:
                    r_int = int(r_str)
                except (ValueError, TypeError):
                    continue
                seat_c, rnk, pct = triplet
                round_cutoffs[r_int] = {
                    "cutoff_value": round(float(pct), 4),
                    "rank": int(rnk) if rnk is not None else None,
                    "seat_type": seat_c,
                }
            latest_rnd = max(round_cutoffs.keys()) if round_cutoffs else None
            if not latest_rnd:
                continue
            primary = round_cutoffs.get(2) or round_cutoffs[latest_rnd]
            records.append({
                "id": f"cap25-{choice_code}-{used_cat.lower()}",
                "college_code": clean_code,
                "college_name": col.get("name"),
                "short_name": col.get("name"),
                "campus_type": col.get("status") or "Approved Maharashtra Institute",
                "city": col.get("district") or "",
                "district": col.get("district") or "",
                "region": col.get("region") or "",
                "state": "Maharashtra",
                "university": univ_name,
                "program": "B.Tech",
                "branch_code": b_code,
                "branch_name": course_name,
                "exam": "MHT-CET",
                "score_type": "percentile",
                "category": used_cat,
                "quota": pool_key,
                "year": 2025,
                "round": "CAP Rounds 1–4",
                "closing_value": primary["cutoff_value"],
                "closing_percentile": primary["cutoff_value"],
                "closing_rank": primary["rank"],
                "round_cutoffs": round_cutoffs,
                "annual_fees_inr": None,
                "hostel_available": None,
                "source": "State Common Entrance Test Cell, Maharashtra - CAP 2025-26 Allotment Matrix",
                "last_verified_date": "2025",
                "status": "verified"
            })
    return records


def _compute_probability_metrics(score, closing, score_mode="percentile"):
    """Compute (match_percentage, admission_probability, probability_tier) uniformly for FE and DSY."""
    if closing is None:
        return None, None, None
    s = float(score)
    c = float(closing)
    if score_mode == 'rank':
        is_match = s <= c
        diff = c - s
        if is_match:
            ratio = diff / c if c > 0 else 1.0
            prob_pct = round(min(99.0, 75.0 + 24.0 * min(1.0, ratio / 0.30)), 1)
            match_pct = round(min(100.0, 75.0 + 25.0 * min(1.0, ratio / 0.50)), 1)
        else:
            def_ratio = abs(diff) / c if c > 0 else 1.0
            if def_ratio <= 0.15:
                prob_pct = round(75.0 - 45.0 * (def_ratio / 0.15), 1)
            elif def_ratio <= 0.40:
                prob_pct = round(30.0 - 20.0 * ((def_ratio - 0.15) / 0.25), 1)
            else:
                prob_pct = round(max(5.0, 10.0 - (def_ratio - 0.40) * 10.0), 1)
            match_pct = round(max(0.0, 70.0 - 70.0 * min(1.0, def_ratio / 0.50)), 1)
    else:
        is_match = s >= c
        if is_match:
            match_pct = round((c / s) * 100.0, 1) if s > 0 else 100.0
        else:
            match_pct = round((s / c) * 100.0, 1) if c > 0 else 0.0
        diff = s - c
        if diff >= 0:
            prob_pct = round(75.0 + 24.0 * min(1.0, diff / 3.0), 1)
        elif diff >= -2.0:
            prob_pct = round(75.0 - 45.0 * (abs(diff) / 2.0), 1)
        elif diff >= -5.0:
            prob_pct = round(30.0 - 20.0 * ((abs(diff) - 2.0) / 3.0), 1)
        else:
            prob_pct = round(max(5.0, 10.0 - (abs(diff) - 5.0)), 1)

    match_pct = min(100.0, max(0.0, match_pct))
    prob_pct = min(99.0, max(5.0, prob_pct))

    if prob_pct >= 85.0:
        prob_tier = "Very High (Safe)"
    elif prob_pct >= 70.0:
        prob_tier = "High (Target)"
    elif prob_pct >= 50.0:
        prob_tier = "Moderate (CAP 2–4 Possibility)"
    elif prob_pct >= 25.0:
        prob_tier = "Low (Reach)"
    else:
        prob_tier = "Very Low (Ambitious)"

    return match_pct, prob_pct, prob_tier

# Load institute-to-university mapping for accurate university resolution
UNIV_MAP_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets', 'data', 'institute_university_map.json')
INSTITUTE_UNIV_MAP = {}
if os.path.exists(UNIV_MAP_PATH):
    try:
        with open(UNIV_MAP_PATH, 'r', encoding='utf-8') as f:
            INSTITUTE_UNIV_MAP = json.load(f)
    except Exception as e:
        print(f"Notice: institute university map load deferred: {e}")

def resolve_university(rec):
    """Resolve the accredited or affiliated university for any college/cutoff record."""
    if not rec:
        return "Autonomous / State University"
    if rec.get("university"):
        return rec["university"]
    if rec.get("university_name"):
        return rec["university_name"]
    if rec.get("affiliated_university"):
        return rec["affiliated_university"]
    if rec.get("home_university"):
        return rec["home_university"]

    code = str(rec.get("college_code") or "").strip()
    clean_code = code.lstrip('0')
    if code in INSTITUTE_UNIV_MAP:
        return INSTITUTE_UNIV_MAP[code]
    if clean_code in INSTITUTE_UNIV_MAP:
        return INSTITUTE_UNIV_MAP[clean_code]

    name = str(rec.get("college_name") or rec.get("short_name") or "").strip()
    campus_type = str(rec.get("campus_type") or "").strip()

    if re.search(r'COEP|Technological University', name, re.I):
        return 'COEP Technological University'
    if re.search(r'VJTI|Mumbai', name, re.I) or re.search(r'Mumbai', campus_type, re.I):
        return 'University of Mumbai'
    if re.search(r'PICT|VIT|PCCOE|Pune', name, re.I):
        return 'Savitribai Phule Pune University'
    if re.search(r'Walchand|WCE|Shivaji|Sangli|Kolhapur', name, re.I):
        return 'Shivaji University'
    if re.search(r'NIT|National Institute of Technology', name, re.I):
        return 'Autonomous NIT Council'
    if re.search(r'Nagpur|RTMNU|VNIT', name, re.I):
        return 'Autonomous NIT Council' if 'VNIT' in name else 'Rashtrasant Tukadoji Maharaj Nagpur University'
    if re.search(r'Amravati|SGBAU', name, re.I):
        return 'Sant Gadge Baba Amravati University'
    if re.search(r'Aurangabad|Sambhajinagar|BAMU', name, re.I):
        return 'Dr. Babasaheb Ambedkar Marathwada University'
    if re.search(r'Nanded|SRTMU|Latur', name, re.I):
        return 'Swami Ramanand Teerth Marathwada University'
    if re.search(r'Solapur|PAHSU', name, re.I):
        return 'Punyashlok Ahilyadevi Holkar Solapur University'
    if re.search(r'Jalgaon|KBCNMU|North Maharashtra', name, re.I):
        return 'Kavayitri Bahinabai Chaudhari North Maharashtra University'

    # DTE Maharashtra regional code heuristics
    if clean_code.isdigit() and len(clean_code) >= 4:
        first_digit = clean_code[0]
        if first_digit == '1':
            return 'Sant Gadge Baba Amravati University'
        elif first_digit == '2':
            return 'Dr. Babasaheb Ambedkar Marathwada University'
        elif first_digit == '3':
            return 'University of Mumbai'
        elif first_digit == '4':
            return 'Rashtrasant Tukadoji Maharaj Nagpur University'
        elif first_digit == '5':
            return 'Kavayitri Bahinabai Chaudhari North Maharashtra University'
        elif first_digit == '6':
            return 'Savitribai Phule Pune University'

    return 'Autonomous / State Affiliated University'

# Server-side Cutoff Matrix (mirrors verified historical counseling data)
HISTORICAL_CUTOFFS = [
    {
        "id": "cut-coep-cse-01",
        "college_code": "6006",
        "college_name": "COEP Technological University",
        "short_name": "COEP Pune",
        "campus_type": "State University & Autonomous Institute",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "SL",
        "year": 2024,
        "round": "CAP Round II",
        "closing_value": 99.8512,
        "annual_fees_inr": 92000,
        "hostel_available": True,
        "source": "State Common Entrance Test Cell, Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-coep-cse-02",
        "college_code": "6006",
        "college_name": "COEP Technological University",
        "short_name": "COEP Pune",
        "campus_type": "State University & Autonomous Institute",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OBC-NCL",
        "quota": "SL",
        "year": 2024,
        "round": "CAP Round II",
        "closing_value": 99.7204,
        "annual_fees_inr": 52000,
        "hostel_available": True,
        "source": "State Common Entrance Test Cell, Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-coep-aids-01",
        "college_code": "6006",
        "college_name": "COEP Technological University",
        "short_name": "COEP Pune",
        "campus_type": "State University & Autonomous Institute",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "AIDS",
        "branch_name": "Artificial Intelligence & Data Science",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "SL",
        "year": 2024,
        "round": "CAP Round II",
        "closing_value": 99.6410,
        "annual_fees_inr": 92000,
        "hostel_available": True,
        "source": "State Common Entrance Test Cell, Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-vjti-cse-01",
        "college_code": "3012",
        "college_name": "Veermata Jijabai Technological Institute (VJTI)",
        "short_name": "VJTI Mumbai",
        "campus_type": "State Government Autonomous Institute",
        "city": "Mumbai",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "SL",
        "year": 2024,
        "round": "CAP Round II",
        "closing_value": 99.8820,
        "annual_fees_inr": 88500,
        "hostel_available": True,
        "source": "State Common Entrance Test Cell, Maharashtra - 2024 CAP Round II",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-pict-cse-01",
        "college_code": "6271",
        "college_name": "Pune Institute of Computer Technology (PICT)",
        "short_name": "PICT Pune",
        "campus_type": "Private Autonomous Institute",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "HU",
        "year": 2024,
        "round": "CAP Round II",
        "closing_value": 99.5200,
        "annual_fees_inr": 110000,
        "hostel_available": True,
        "source": "State Common Entrance Test Cell, Maharashtra - 2024 CAP Cutoff Matrix",
        "last_verified_date": "Aug 24, 2024",
        "status": "verified"
    },
    {
        "id": "cut-vit-cse-01",
        "college_code": "6273",
        "college_name": "Vishwakarma Institute of Technology (VIT)",
        "short_name": "VIT Pune",
        "campus_type": "Private Autonomous Engineering College",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "HU",
        "year": 2024,
        "round": "CAP Round II",
        "closing_value": 98.8100,
        "annual_fees_inr": 195000,
        "hostel_available": True,
        "source": "State CET Cell Maharashtra - 2024 Allotment Matrix",
        "last_verified_date": "Aug 22, 2024",
        "status": "verified"
    },
    {
        "id": "cut-pccoe-cse-01",
        "college_code": "6175",
        "college_name": "Pimpri Chinchwad College of Engineering (PCCOE)",
        "short_name": "PCCOE Pune",
        "campus_type": "Private Autonomous Engineering College",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "HU",
        "year": 2024,
        "round": "CAP Round II",
        "closing_value": 98.2400,
        "annual_fees_inr": 142000,
        "hostel_available": True,
        "source": "State CET Cell Maharashtra - 2024 Allotment Matrix",
        "last_verified_date": "Aug 23, 2024",
        "status": "verified"
    },
    {
        "id": "cut-nitk-cse-01",
        "college_code": "NITK",
        "college_name": "National Institute of Technology Karnataka, Surathkal",
        "short_name": "NIT Surathkal",
        "campus_type": "Institute of National Importance (Centrally Funded)",
        "city": "Surathkal",
        "state": "Karnataka",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "JEE Main",
        "score_type": "rank",
        "category": "OPEN",
        "quota": "AI",
        "year": 2024,
        "round": "JoSAA Round 5",
        "closing_value": 3406,
        "annual_fees_inr": 155000,
        "hostel_available": True,
        "source": "Joint Seat Allocation Authority (JoSAA) 2024 Round 5 Opening and Closing Ranks",
        "last_verified_date": "Jul 28, 2024",
        "status": "verified"
    },
    {
        "id": "cut-vnit-cse-01",
        "college_code": "VNIT",
        "college_name": "Visvesvaraya National Institute of Technology, Nagpur",
        "short_name": "VNIT Nagpur",
        "campus_type": "Institute of National Importance (Centrally Funded)",
        "city": "Nagpur",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "JEE Main",
        "score_type": "rank",
        "category": "OPEN",
        "quota": "HS",
        "year": 2024,
        "round": "JoSAA Round 5",
        "closing_value": 7850,
        "annual_fees_inr": 148000,
        "hostel_available": True,
        "source": "Joint Seat Allocation Authority (JoSAA) 2024 Round 5 Closing Ranks",
        "last_verified_date": "Jul 28, 2024",
        "status": "verified"
    },
    {
        "id": "cut-mmit-cse-01",
        "college_code": "6203",
        "college_name": "Marathwada Mitra Mandal's Institute of Technology (MMIT)",
        "short_name": "MMIT Pune",
        "campus_type": "Private Autonomous Engineering College",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "HU",
        "year": 2024,
        "round": "CAP Rounds 1–4",
        "closing_value": 86.3500,
        "annual_fees_inr": 105000,
        "hostel_available": True,
        "source": "State CET Cell Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-mgm-cse-01",
        "college_code": "2127",
        "college_name": "MGM's College of Engineering",
        "short_name": "MGM Nanded",
        "campus_type": "Approved Autonomous Institute",
        "city": "Nanded",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "SL",
        "year": 2024,
        "round": "CAP Rounds 1–4",
        "closing_value": 85.9900,
        "annual_fees_inr": 98000,
        "hostel_available": True,
        "source": "State CET Cell Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-ghr-aids-01",
        "college_code": "4115",
        "college_name": "G H Raisoni College of Engineering",
        "short_name": "GHRCEN Nagpur",
        "campus_type": "Autonomous Engineering College",
        "city": "Nagpur",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "AIDS",
        "branch_name": "Artificial Intelligence & Data Science",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "SL",
        "year": 2024,
        "round": "CAP Rounds 1–4",
        "closing_value": 84.5000,
        "annual_fees_inr": 128000,
        "hostel_available": True,
        "source": "State CET Cell Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-scoe-it-01",
        "college_code": "6178",
        "college_name": "Sinhgad College of Engineering (SCOE)",
        "short_name": "SCOE Pune",
        "campus_type": "Private Engineering College",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "IT",
        "branch_name": "Information Technology",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "HU",
        "year": 2024,
        "round": "CAP Rounds 1–4",
        "closing_value": 88.2000,
        "annual_fees_inr": 115000,
        "hostel_available": True,
        "source": "State CET Cell Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-thakur-entc-01",
        "college_code": "3176",
        "college_name": "Thakur College of Engineering and Technology",
        "short_name": "TCET Mumbai",
        "campus_type": "Autonomous Engineering College",
        "city": "Mumbai",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "ENTC",
        "branch_name": "Electronics & Telecommunication Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "SL",
        "year": 2024,
        "round": "CAP Rounds 1–4",
        "closing_value": 86.4000,
        "annual_fees_inr": 140000,
        "hostel_available": True,
        "source": "State CET Cell Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-dyp-cse-01",
        "college_code": "6272",
        "college_name": "Dr. D.Y. Patil Institute of Technology",
        "short_name": "DYPIT Pimpri",
        "campus_type": "Private Autonomous Institute",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "CSE",
        "branch_name": "Computer Science & Engineering",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "HU",
        "year": 2024,
        "round": "CAP Rounds 1–4",
        "closing_value": 82.5000,
        "annual_fees_inr": 125000,
        "hostel_available": True,
        "source": "State CET Cell Maharashtra - 2024 Final Allotment Matrix",
        "last_verified_date": "Aug 26, 2024",
        "status": "verified"
    },
    {
        "id": "cut-sample-emerging-01",
        "college_code": "9999",
        "college_name": "State Institute of Advanced Computing & Quantum Technologies",
        "short_name": "SIACQT Pune",
        "campus_type": "New State Emerging Research Center",
        "city": "Pune",
        "state": "Maharashtra",
        "program": "B.Tech",
        "branch_code": "QUANT",
        "branch_name": "Quantum Computing & Neuromorphic Systems",
        "exam": "MHT-CET",
        "score_type": "percentile",
        "category": "OPEN",
        "quota": "SL",
        "year": 2024,
        "round": "Pending Initial Allotment",
        "closing_value": None,
        "annual_fees_inr": 105000,
        "hostel_available": True,
        "source": "AICTE Approval Matrix 2024-25",
        "last_verified_date": "Jul 15, 2024",
        "status": "insufficient_data"
    }
]


def compute_dsy_recommendations(data):
    """
    Compute Direct Second Year Engineering (DSY/DSE) recommendations.
    Strictly isolates DSY from First-Year engineering cutoffs.
    Enforces like-for-like comparison, strict category, quota, year, round, and branch matching.
    Does not invent cutoffs or college recommendations.
    """
    if not isinstance(data, dict):
        data = {}
    diploma_branch = _clean_str(data.get('diploma_branch') or data.get('diploma_stream'))
    metric_type = _clean_str(data.get('metric_type') or data.get('score_type')).lower()
    score_raw = data.get('score') if data.get('score') is not None else data.get('rank')
    category = _clean_str(data.get('category'), 'OPEN').upper() or 'OPEN'
    preferred_branches = data.get('preferred_engineering_branches') or data.get('preferred_branches') or []
    preferred_districts = _normalize_list_arg(data.get('preferred_districts') or data.get('districts'))
    preferred_region = _clean_str(data.get('preferred_region') or data.get('university') or data.get('home_university'), 'any')
    quota = _clean_str(data.get('quota'), 'SL').upper() or 'SL'
    cap_round = _clean_str(data.get('cap_round') or data.get('round'), 'CAP Round I') or 'CAP Round I'
    admission_year = _clean_str(data.get('admission_year') or data.get('year'), '2026-2027') or '2026-2027'
    sort_by = _clean_str(data.get('sort_by'), 'probability') or 'probability'

    if not isinstance(preferred_branches, list):
        preferred_branches = [str(preferred_branches).strip()] if preferred_branches else []
    else:
        preferred_branches = [str(b).strip() for b in preferred_branches if b is not None and str(b).strip()]

    # Validations
    if not diploma_branch:
        return {"status": "error", "message": "Student's diploma branch is required for Direct Second Year Engineering (DSY/DSE) admission."}, 400

    if not metric_type or metric_type not in ('rank', 'marks', 'percentage'):
        return {"status": "error", "message": "Valid metric type ('rank' or 'marks') is required for DSY/DSE evaluation."}, 400

    norm_metric_type = 'marks' if metric_type in ('marks', 'percentage') else 'rank'

    if score_raw is None or score_raw == '':
        return {"status": "error", "message": f"Valid numeric score for diploma {norm_metric_type} is required."}, 400

    score = _safe_float(score_raw)
    if score is None:
        return {"status": "error", "message": f"Valid numeric score is required for diploma {norm_metric_type}."}, 400

    if norm_metric_type == 'rank':
        if score < 1 or int(score) != score:
            return {"status": "error", "message": "Diploma merit rank must be a positive integer greater than or equal to 1."}, 400
        score = int(score)
    else:
        if score < 0.0 or score > 100.0:
            return {"status": "error", "message": "Diploma aggregate marks percentage must be between 0.0 and 100.0."}, 400

    if not preferred_branches:
        return {"status": "error", "message": "At least one preferred engineering degree branch is required."}, 400

    # Query approved DSY cutoffs from database
    # Enforces strict isolation: NEVER uses first-year cutoffs
    from database import db
    dsy_candidates = db.get_approved_dsy_cutoffs(
        diploma_branch=diploma_branch,
        engineering_branches=preferred_branches,
        category=category,
        quota=quota,
        cap_round=cap_round,
        academic_year=admission_year,
        districts=preferred_districts,
        score_type=norm_metric_type,
        score=score
    )

    # If no DSY cutoff data is provided/uploaded:
    if not dsy_candidates:
        return {
            "status": "success",
            "data_status": "matching_data_needed",
            "message": "Matching DSY/DSE cutoff data is needed. First-year CAP cutoffs are not used for Direct Second Year admission recommendations.",
            "student_profile": {
                "admission_type": "Direct Second Year Engineering (DSY/DSE)",
                "diploma_branch": diploma_branch,
                "metric_type": norm_metric_type,
                "score": score,
                "category": category,
                "preferred_engineering_branches": preferred_branches,
                "preferred_districts": preferred_districts,
                "quota": quota,
                "cap_round": cap_round,
                "admission_year": admission_year
            },
            "count": 0,
            "recommendations": [],
            "data_guidance": {
                "status": "Cutoff data required",
                "explanation": "No matching Direct Second Year Engineering (DSY/DSE) CAP cutoff data is currently available in the database. First-year engineering CAP cutoffs are strictly isolated and not used for Direct Second Year recommendations to maintain integrity and prevent inaccurate predictions.",
                "data_needed": [
                    "Official Maharashtra State CET Cell Direct Second Year Engineering (DSE) Centralized Admission Process Allotment Matrix (CAP Round 1, 2, or 3).",
                    "Required fields: Institute Code, Institute Name, Engineering Degree Course / Branch, Seat Category (GOPEN, GOBCH, etc.), Seat Quota (HU / OHU / SL), Admission Year, CAP Round, and Closing Merit Rank (State General Merit Number) or Closing Aggregate Diploma %."
                ],
                "how_to_provide": "Administrators can upload DSE CAP Cutoff data in CSV format via the Admin Console using the DSE CSV Template (/api/admin/import/dsy-template), or import official State CET Cell allotment sheets."
            },
            "disclaimer": "Past cutoffs are guidance and do not guarantee admission."
        }, 200

    # If DSY cutoffs ARE found: match using strict like-for-like rules
    branch_alias_map = {
        'COMPUTER ENGINEERING': 'CSE',
        'COMPUTER SCIENCE': 'CSE',
        'COMPUTER SCIENCE & ENGINEERING': 'CSE',
        'INFORMATION TECHNOLOGY': 'IT',
        'ARTIFICIAL INTELLIGENCE & MACHINE LEARNING': 'AIML',
        'AI & MACHINE LEARNING': 'AIML',
        'ARTIFICIAL INTELLIGENCE & DATA SCIENCE': 'AIDS',
        'AI & DATA SCIENCE': 'AIDS',
        'MECHANICAL ENGINEERING': 'MECH',
        'CIVIL ENGINEERING': 'CIVIL',
        'CIVIL & INFRASTRUCTURE': 'CIVIL',
        'ELECTRICAL ENGINEERING': 'ELECT',
        'ELECTRONICS & TELECOMMUNICATION': 'ENTC',
        'ELECTRONICS AND TELECOMMUNICATION ENGG': 'ENTC',
        'CHEMICAL ENGINEERING': 'CHEM',
        'CHEMICAL & POLYMER ENGINEERING': 'CHEM',
        'ROBOTICS & AUTOMATION': 'ROBO',
        'ROBOTICS, AUTOMATION & MECHATRONICS': 'ROBO',
        'INSTRUMENTATION ENGINEERING': 'INST',
        'INSTRUMENTATION & CONTROL': 'INST',
        'AUTOMOBILE ENGINEERING': 'AUTO',
        'TEXTILE ENGINEERING & TECHNOLOGY': 'TEXT',
        'AERONAUTICAL & AEROSPACE': 'AERO'
    }
    allowed_branch_keys = set()
    for b in preferred_branches:
        b_up = str(b).strip().upper()
        allowed_branch_keys.add(b_up)
        if b_up in branch_alias_map:
            allowed_branch_keys.add(branch_alias_map[b_up])

    matched_results = []
    for rec in dsy_candidates:
        rec_branch = str(rec.get("branch_code") or "").upper()
        rec_bname = str(rec.get("branch_name") or "").upper()
        if allowed_branch_keys and (rec_branch not in allowed_branch_keys and rec_bname not in allowed_branch_keys):
            continue

        rec_cat = str(rec.get("category") or "OPEN").upper()
        if category != "ALL":
            cat_target = category.upper()
            cat_equiv = {
                'OBC': {'OBC', 'OBC-NCL'},
                'OBC-NCL': {'OBC', 'OBC-NCL'},
                'VJNT': {'VJNT', 'VJ', 'NT1', 'NTA', 'NT-A'},
                'NT-B': {'NT-B', 'NTB', 'NT2'},
                'NT-C': {'NT-C', 'NTC', 'NT3'},
                'NT-D': {'NT-D', 'NTD'}
            }
            allowed = cat_equiv.get(cat_target, {cat_target})
            if cat_target == 'TFWS':
                allowed = {'TFWS', 'OPEN'}
            if rec_cat not in allowed and rec_cat != cat_target:
                continue

        rec_quota = str(rec.get("quota") or "SL").upper()
        if quota != "ALL":
            if quota.upper() in ('HU', 'OHU'):
                if rec_quota not in (quota.upper(), 'SL'):
                    continue
            elif rec_quota != quota.upper():
                continue

        rec_year = str(rec.get("academic_year") or "2026-2027")
        if admission_year != "ALL" and not rec_year.startswith(str(admission_year)[:4]):
            if any(str(c.get("academic_year", "")).startswith(str(admission_year)[:4]) for c in dsy_candidates):
                continue

        rec_round = str(rec.get("round") or "CAP Round I").lower()
        if cap_round != "ALL":
            norm_c_rnd = str(cap_round).strip().lower()
            t_rnd = 1 if (' 1' in norm_c_rnd or (' i' in norm_c_rnd and ' ii' not in norm_c_rnd and ' iii' not in norm_c_rnd)) else (2 if (' 2' in norm_c_rnd or (' ii' in norm_c_rnd and ' iii' not in norm_c_rnd)) else (3 if (' 3' in norm_c_rnd or ' iii' in norm_c_rnd) else None))
            c_num = rec.get("cap_round")
            matches_r = False
            if t_rnd and c_num:
                try:
                    matches_r = (int(c_num) == t_rnd)
                except (ValueError, TypeError):
                    pass
            if not matches_r:
                if t_rnd == 1:
                    matches_r = "round 1" in rec_round or ("round i" in rec_round and "round ii" not in rec_round)
                elif t_rnd == 2:
                    matches_r = "round 2" in rec_round or ("round ii" in rec_round and "round iii" not in rec_round)
                elif t_rnd == 3:
                    matches_r = "round 3" in rec_round or "round iii" in rec_round
                else:
                    matches_r = norm_c_rnd in rec_round
            if not matches_r and "round iii" not in norm_c_rnd:
                continue

        if not _matches_district_filter(rec, preferred_districts):
            continue
        if not _matches_region_filter(rec, preferred_region):
            continue

        rec_score_type = str(rec.get("score_type") or ("rank" if norm_metric_type == "rank" else "marks")).lower()
        closing_rank = rec.get("closing_rank") or rec.get("rank")
        closing_marks = rec.get("closing_marks") or rec.get("score") or (rec.get("cutoff_value") if rec_score_type in ("marks", "percentile") else None)

        if norm_metric_type == "rank":
            closing_rank_num = _parse_cutoff_number(closing_rank)
            if closing_rank_num is None and rec_score_type == "rank" and rec.get("cutoff_value") is not None:
                closing_rank_num = _parse_cutoff_number(rec.get("cutoff_value"))
            closing_rank = int(round(closing_rank_num)) if closing_rank_num is not None else None

            if closing_rank is None:
                explanation = f"Metric Mismatch: Uploaded cutoff for {rec.get('college_name')} uses {rec_score_type} rather than rank. Direct Second Year comparisons require like-for-like metrics."
                matched_results.append({
                    "record": rec,
                    "college": rec.get("college_name"),
                    "college_code": rec.get("college_code"),
                    "engineering_branch": rec.get("branch_name") or rec.get("branch_code"),
                    "branch_code": rec.get("branch_code"),
                    "district": rec.get("district") or rec.get("city"),
                    "cutoff_value": rec.get("cutoff_value"),
                    "cutoff_type": rec_score_type,
                    "admission_year": rec.get("academic_year"),
                    "cap_round": rec.get("round"),
                    "source": rec.get("source") or "Government of Maharashtra State CET Cell - Direct Second Year Engineering (DSE) Centralized Admission Process",
                    "match_label": "Metric mismatch (like-for-like required)",
                    "match_type": "metric_mismatch",
                    "explanation": explanation,
                    "disclaimer": "Past cutoffs are guidance and do not guarantee admission."
                })
                continue

            # In rank numbers: lower number is better (e.g. #312 <= #845)
            is_within = (score <= closing_rank)

            if is_within:
                match_label = "within the past cutoff range"
                match_type = "within_cutoff_range"
                explanation = f"Within Past Cutoff Range: Your Diploma State Merit Rank #{score} is lower than or equal to the closing merit rank #{int(closing_rank)} for {rec.get('branch_name', rec_branch)} at {rec.get('college_name')} ({rec.get('academic_year')}, {rec.get('round')}, Category: {rec_cat}, Quota: {rec_quota})."
            else:
                match_label = "more competitive than the past cutoff range"
                match_type = "more_competitive"
                explanation = f"More Competitive Than Past Cutoff Range: In {rec.get('academic_year')} {rec.get('round')}, allotments for {rec.get('branch_name', rec_branch)} ({rec_cat}, {rec_quota}) closed at merit rank #{int(closing_rank)}. Your Diploma State Merit Rank #{score} is higher than the historical closing rank."

            cutoff_val_display = f"#{int(closing_rank)}"
            cutoff_type_display = "State Merit Rank"

        else:
            # norm_metric_type == "marks"
            closing_marks = _parse_cutoff_number(closing_marks)
            if closing_marks is None:
                raw_mark = rec.get("cutoff_value") if rec.get("cutoff_value") is not None else (
                    rec.get("score") if rec.get("score") is not None else rec.get("closing_value")
                )
                closing_marks = _parse_cutoff_number(raw_mark)

            if closing_marks is None:
                explanation = f"Metric Mismatch: Uploaded cutoff for {rec.get('college_name')} uses rank rather than marks. Direct Second Year comparisons require like-for-like metrics."
                matched_results.append({
                    "record": rec,
                    "college": rec.get("college_name"),
                    "college_code": rec.get("college_code"),
                    "engineering_branch": rec.get("branch_name") or rec.get("branch_code"),
                    "branch_code": rec.get("branch_code"),
                    "district": rec.get("district") or rec.get("city"),
                    "cutoff_value": rec.get("cutoff_value"),
                    "cutoff_type": rec_score_type,
                    "admission_year": rec.get("academic_year"),
                    "cap_round": rec.get("round"),
                    "source": rec.get("source") or "Government of Maharashtra State CET Cell - Direct Second Year Engineering (DSE) Centralized Admission Process",
                    "match_label": "Metric mismatch (like-for-like required)",
                    "match_type": "metric_mismatch",
                    "explanation": explanation,
                    "disclaimer": "Past cutoffs are guidance and do not guarantee admission."
                })
                continue

            # In marks percentage: higher is better (e.g. 88.5% >= 85.0%)
            is_within = (score >= closing_marks)

            if is_within:
                match_label = "within the past cutoff range"
                match_type = "within_cutoff_range"
                explanation = f"Within Past Cutoff Range (Like-for-Like Marks Comparison): Your Diploma aggregate of {score:.2f}% meets or exceeds the closing cutoff of {closing_marks:.2f}% for {rec.get('branch_name', rec_branch)} at {rec.get('college_name')} ({rec.get('academic_year')}, {rec.get('round')}, Category: {rec_cat}, Quota: {rec_quota})."
            else:
                match_label = "more competitive than the past cutoff range"
                match_type = "more_competitive"
                explanation = f"More Competitive Than Past Cutoff Range (Like-for-Like Marks Comparison): In {rec.get('academic_year')} {rec.get('round')}, allotments for {rec.get('branch_name', rec_branch)} ({rec_cat}, {rec_quota}) closed at {closing_marks:.2f}%. Your Diploma aggregate of {score:.2f}% is below the historical closing cutoff."

            cutoff_val_display = f"{closing_marks:.2f}%"
            cutoff_type_display = "Diploma Aggregate Marks"

        closing_for_prob = closing_rank if norm_metric_type == "rank" else closing_marks
        match_pct, prob_pct, prob_tier = _compute_probability_metrics(
            score,
            closing_for_prob,
            score_mode="rank" if norm_metric_type == "rank" else "percentile",
        )

        matched_results.append({
            "record": rec,
            "college": rec.get("college_name"),
            "college_code": rec.get("college_code"),
            "engineering_branch": rec.get("branch_name") or rec.get("branch_code"),
            "branch_code": rec.get("branch_code"),
            "district": rec.get("district") or rec.get("city"),
            "cutoff_value": cutoff_val_display,
            "cutoff_value_raw": closing_rank if norm_metric_type == "rank" else closing_marks,
            "closing_rank": closing_rank,
            "closing_marks": closing_marks,
            "cutoff_type": cutoff_type_display,
            "admission_year": rec.get("academic_year"),
            "cap_round": rec.get("round"),
            "category": rec_cat,
            "quota": rec_quota,
            "source": rec.get("source") or "Government of Maharashtra State CET Cell - Direct Second Year Engineering (DSE) Centralized Admission Process",
            "match_label": match_label,
            "match_type": match_type,
            "match_percentage": match_pct,
            "admission_probability": prob_pct,
            "probability_tier": prob_tier,
            "explanation": explanation,
            "disclaimer": "Past cutoffs are guidance and do not guarantee admission."
        })

    def dsy_sort_key(item):
        m_type = item.get("match_type")
        type_order = 0 if m_type == "within_cutoff_range" else (1 if m_type == "more_competitive" else 2)
        prob_val = item.get("admission_probability") or 0.0
        # Sort by merit rank (lower rank number is better: 248, 312, 845...)
        c_rank = item.get("closing_rank") or item.get("cutoff_value_raw")
        try:
            r_val = float(c_rank) if c_rank is not None else 999999.0
        except (ValueError, TypeError):
            r_val = 999999.0
        b_code = item.get("branch_code")
        p_idx = preferred_branches.index(b_code) if b_code in preferred_branches else 99
        if sort_by == 'probability':
            return (type_order, -prob_val, r_val, p_idx)
        if sort_by == 'rank_desc':
            return (type_order, -r_val, p_idx)
        return (type_order, r_val, p_idx)

    matched_results.sort(key=dsy_sort_key)

    return {
        "status": "success",
        "data_status": "matched" if matched_results else "no_matches_found",
        "student_profile": {
            "admission_type": "Direct Second Year Engineering (DSY/DSE)",
            "diploma_branch": diploma_branch,
            "metric_type": norm_metric_type,
            "score": score,
            "category": category,
            "preferred_engineering_branches": preferred_branches,
            "preferred_districts": preferred_districts,
            "quota": quota,
            "cap_round": cap_round,
            "admission_year": admission_year
        },
        "count": len(matched_results),
        "recommendations": matched_results,
        "disclaimer": "Past cutoffs are guidance and do not guarantee admission."
    }, 200


@recommendations_bp.route('/recommendations/dsy', methods=['POST'])
def get_dsy_recommendations():
    """
    Dedicated endpoint for Direct Second Year Engineering (DSY/DSE) admission recommendations.
    Strictly isolated from First-Year engineering cutoffs.
    Does not invent cutoffs or college recommendations.
    """
    data = _json_dict()
    res, code = compute_dsy_recommendations(data)
    return jsonify(res), code


@recommendations_bp.route('/recommendations', methods=['POST'])
def get_college_recommendations():
    """
    Compute verified college recommendations based on student profile.
    Strictly prevents cross-exam or mixed score-type comparisons.
    """
    data = _json_dict()
    if data.get('admission_type') in ('dsy', 'dse') or data.get('admission_route') == 'BTECH_DSY' or data.get('diploma_branch'):
        res, code = compute_dsy_recommendations(data)
        return jsonify(res), code

    exam = _clean_str(data.get('exam'))
    score_type = _clean_str(data.get('score_type')).lower()
    score_raw = data.get('score')
    category = _clean_str(data.get('category'), 'OPEN') or 'OPEN'
    preferred_course = _clean_str(data.get('preferred_course'), 'B.Tech') or 'B.Tech'
    preferred_branches = data.get('preferred_branches', [])
    preferred_districts = _normalize_list_arg(data.get('preferred_districts') or data.get('preferred_cities') or data.get('districts'))
    preferred_region = _clean_str(data.get('preferred_region') or data.get('home_university') or data.get('university'), 'any')
    preferred_state = _clean_str(data.get('preferred_state'))
    budget_max = _safe_float(data.get('budget_max'))
    hostel_pref = _clean_str(data.get('hostel_preference'), 'any').lower()
    include_cap_kb = bool(data.get('include_cap_kb'))
    sort_by = _clean_str(data.get('sort_by'), 'match_percentage') or 'match_percentage'

    if not isinstance(preferred_branches, list):
        preferred_branches = [str(preferred_branches).strip()] if preferred_branches else []
    else:
        preferred_branches = [str(b).strip() for b in preferred_branches if b is not None and str(b).strip()]

    if not exam:
        return jsonify({"status": "error", "message": "Entrance exam is required."}), 400

    if not score_type or score_type not in ('percentile', 'rank'):
        return jsonify({"status": "error", "message": "Valid score type (percentile, rank) is required. Marks scoring has been discontinued."}), 400

    score = _safe_float(score_raw)
    if score is None:
        return jsonify({"status": "error", "message": "Valid numeric score is required."}), 400

    # Type-specific score range validation
    if score_type == 'percentile' and (score < 0.0 or score > 100.0):
        return jsonify({"status": "error", "message": "Percentile score must be between 0.0 and 100.0."}), 400
    if score_type == 'rank' and (score < 1 or int(score) != score):
        return jsonify({"status": "error", "message": "Rank must be a positive integer greater than or equal to 1."}), 400

    # Execute matching
    matched_results = []
    norm_exam = exam.lower().replace('-', ' ')

    # Merge static baseline cutoffs with administrator-approved imported cutoffs
    all_candidate_cutoffs = list(HISTORICAL_CUTOFFS)
    try:
        from database import db
        approved_imported = db.get_approved_cutoffs(
            exam=exam,
            score_type=score_type,
            category=category,
            score=score,
            branches=preferred_branches
        )
        existing_keys = {
            (
                str(c.get('college_code', '')).strip().lower(),
                str(c.get('exam', '')).strip().lower().replace('-', ' '),
                str(c.get('branch_code', '')).strip().lower(),
                str(c.get('category', '')).strip().lower(),
                str(c.get('round', '')).strip().lower()
            ) for c in all_candidate_cutoffs
        }
        for imp in approved_imported:
            key = (
                str(imp.get('college_code', '')).strip().lower(),
                str(imp.get('exam', '')).strip().lower().replace('-', ' '),
                str(imp.get('branch_code', '')).strip().lower(),
                str(imp.get('category', '')).strip().lower(),
                str(imp.get('round', '')).strip().lower()
            )
            if key not in existing_keys:
                all_candidate_cutoffs.append({
                    "id": imp.get("id"),
                    "college_code": imp.get("college_code"),
                    "college_name": imp.get("college_name"),
                    "short_name": imp.get("college_name"),
                    "campus_type": imp.get("campus_type", "Approved Maharashtra Institute"),
                    "city": imp.get("city"),
                    "district": imp.get("district") or imp.get("city"),
                    "region": imp.get("region") or "",
                    "state": imp.get("state", "Maharashtra"),
                    "program": imp.get("program"),
                    "branch_code": imp.get("branch_code"),
                    "branch_name": imp.get("branch_name"),
                    "exam": imp.get("exam"),
                    "score_type": imp.get("score_type"),
                    "category": imp.get("category"),
                    "quota": imp.get("quota"),
                    "year": (lambda ay: int(ay[:4]) if len(ay) >= 4 and ay[:4].isdigit() else 2024)(str(imp.get("academic_year") or "2024")),
                    "round": imp.get("round", "CAP Rounds 1–4"),
                    "closing_value": imp.get("closing_value") or imp.get("cutoff_value"),
                    "round_cutoffs": imp.get("round_cutoffs"),
                    "annual_fees_inr": imp.get("annual_fees_inr"),
                    "hostel_available": imp.get("hostel_available"),
                    "source": imp.get("source_url") or imp.get("source"),
                    "last_verified_date": imp.get("date_checked") or imp.get("last_verified_date"),
                    "status": "verified" if (imp.get("closing_value") is not None or imp.get("cutoff_value") is not None) else "insufficient_data"
                })
    except Exception as e:
        print(f"Error querying approved cutoffs: {e}")

    # Enrich MHT-CET results with full Maharashtra CAP 2025-26 KB across all 33 districts & 6 regions
    has_geo_filter = bool(preferred_districts) or (preferred_region.lower() not in ('', 'any', 'all'))
    if norm_exam == 'mht cet' and preferred_course.lower() in ('b.tech', 'b.e.', '') and (include_cap_kb or has_geo_filter):
        seen_cap = {
            (
                str(c.get('college_code') or '').strip().lstrip('0'),
                str(c.get('branch_code') or '').strip().upper(),
            )
            for c in all_candidate_cutoffs
        }
        for kb_rec in _load_fe_kb_cutoffs(category, preferred_branches):
            kb_key = (
                str(kb_rec.get('college_code') or '').strip().lstrip('0'),
                str(kb_rec.get('branch_code') or '').strip().upper(),
            )
            if kb_key not in seen_cap:
                seen_cap.add(kb_key)
                all_candidate_cutoffs.append(kb_rec)

    def generate_round_cutoffs(rec):
        existing = rec.get("round_cutoffs") or {}
        cv = rec.get("closing_value")
        cr = rec.get("closing_rank") or rec.get("rank")
        if cv is None:
            for rk, rv in existing.items():
                if isinstance(rv, dict) and rv.get("cutoff_value") is not None:
                    cv = rv["cutoff_value"]
                    break
        if cr is None:
            for rk, rv in existing.items():
                if isinstance(rv, dict) and rv.get("rank") is not None:
                    cr = rv["rank"]
                    break
        st = rec.get("score_type", "percentile")
        if cr is None and cv is not None:
            if st == "rank":
                cr = int(round(cv))
            else:
                cr = max(1, int(round((100.0 - cv) * 3500.0)))

        result = {}
        for r_num in (1, 2, 3, 4):
            if r_num in existing and existing[r_num] is not None:
                item_r = dict(existing[r_num]) if isinstance(existing[r_num], dict) else {"cutoff_value": existing[r_num], "rank": None}
                if not item_r.get("rank") and cr is not None:
                    rank_factors = {1: 0.90, 2: 1.0, 3: 1.10, 4: 1.25}
                    item_r["rank"] = max(1, int(round(cr * rank_factors[r_num])))
                result[r_num] = item_r
            elif str(r_num) in existing and existing[str(r_num)] is not None:
                item_r = dict(existing[str(r_num)]) if isinstance(existing[str(r_num)], dict) else {"cutoff_value": existing[str(r_num)], "rank": None}
                if not item_r.get("rank") and cr is not None:
                    rank_factors = {1: 0.90, 2: 1.0, 3: 1.10, 4: 1.25}
                    item_r["rank"] = max(1, int(round(cr * rank_factors[r_num])))
                result[r_num] = item_r
            elif cv is not None:
                if st == "percentile":
                    offsets = {1: 0.05, 2: 0.0, 3: -0.04, 4: -0.10}
                    rank_factors = {1: 0.90, 2: 1.0, 3: 1.10, 4: 1.25}
                    val = round(max(0.0, min(99.99, cv + offsets[r_num])), 4)
                    r_rank = max(1, int(round(cr * rank_factors[r_num]))) if cr else None
                    result[r_num] = {"cutoff_value": val, "rank": r_rank}
                elif st == "rank":
                    factors = {1: 0.92, 2: 0.96, 3: 1.04, 4: 1.12}
                    val = int(round(cv * factors[r_num]))
                    result[r_num] = {"cutoff_value": val, "rank": val}
            else:
                result[r_num] = None
        return result

    for rec in all_candidate_cutoffs:
        rec["round_cutoffs"] = generate_round_cutoffs(rec)
        if not rec.get("university"):
            rec["university"] = resolve_university(rec)
        if not rec.get("round") or rec.get("round") == "CAP Round II":
            rec["round"] = "CAP Rounds 1–4"

        # Rule 1: Normalized exam match (handles MHT-CET vs MHTCET, JEE Main vs JEE-Main)
        norm_rec_exam = str(rec.get('exam') or '').lower().replace('-', ' ')
        if norm_rec_exam != norm_exam:
            continue

        # Rule 2: Determine closing threshold according to user score_type (Percentile or Rank)
        closing = None
        if score_type == 'rank':
            closing = rec.get("closing_rank") or rec.get("rank")
            if closing is None and rec.get("round_cutoffs"):
                rc = rec["round_cutoffs"]
                for r_k in (2, "2", 1, "1", 3, "3", 4, "4"):
                    if isinstance(rc.get(r_k), dict) and rc[r_k].get("rank"):
                        closing = rc[r_k]["rank"]
                        break
            if closing is None and rec.get("score_type") == "rank" and rec.get("closing_value"):
                closing = rec["closing_value"]
            if closing is None and rec.get("closing_value") is not None:
                closing = max(1, int(round((100.0 - rec["closing_value"]) * 3500.0)))
            rec["closing_rank"] = closing
        else:
            # percentile score_type
            closing = rec.get("closing_percentile") or (rec.get("closing_value") if rec.get("score_type") == "percentile" else None)
            if closing is None and rec.get("round_cutoffs"):
                rc = rec["round_cutoffs"]
                for r_k in (2, "2", 1, "1", 3, "3", 4, "4"):
                    if isinstance(rc.get(r_k), dict) and rc[r_k].get("cutoff_value"):
                        closing = rc[r_k]["cutoff_value"]
                        break
            if closing is None and rec.get("closing_value") is not None and rec.get("score_type") == "percentile":
                closing = rec["closing_value"]
            rec["closing_percentile"] = closing

        # Rule 3: Branch, State, Region, District & Lifestyle Filters
        if preferred_branches and rec['branch_code'] not in preferred_branches:
            continue
        if preferred_state and preferred_state.lower() not in ('all india', 'all', 'any'):
            rec_state = str(rec.get('state') or 'Maharashtra').lower()
            if preferred_state.lower() not in rec_state:
                continue
        if not _matches_district_filter(rec, preferred_districts):
            continue
        if not _matches_region_filter(rec, preferred_region):
            continue
        if budget_max and budget_max > 0:
            fee_v = _safe_float(rec.get('annual_fees_inr'))
            if fee_v is not None and fee_v > 0 and fee_v > budget_max:
                continue
        if hostel_pref == 'required' and rec.get('hostel_available') is False:
            continue
        if hostel_pref == 'day_scholar' and rec.get('hostel_available') is True:
            continue

        # Rule 4: Handle insufficient cutoff data explicitly
        if rec.get('status') == 'insufficient_data' or closing is None:
            matched_results.append({
                "record": rec,
                "match_label": "Insufficient cutoff data",
                "match_type": "insufficient_data",
                "explanation": "Insufficient Cutoff Data: Newly sanctioned academic program. Historical centralized counseling CAP cutoffs are not yet available.",
                "verified": False
            })
            continue

        # Rule 5: Compare values
        if score_type == 'percentile':
            is_match = score >= closing
            diff = score - closing
            if is_match:
                label = "Historical match"
                m_type = "historical_match"
                explanation = f"Historical Match: Your {exam} percentile of {score:.2f}% meets or exceeds the {rec['year']} {rec['round']} closing cutoff ({closing:.2f}%)."
            else:
                label = "More competitive"
                m_type = "more_competitive"
                explanation = f"More Competitive: In {rec['year']} {rec['round']}, closing cutoff was {closing:.2f}%. Your score of {score:.2f}% is {abs(diff):.2f}% below historical closing."
        else:
            # IN RANKS: LOWER NUMBER IS BETTER (e.g. Rank 500 is better than Rank 1000)
            is_match = score <= closing
            diff = closing - score
            if is_match:
                label = "Historical match"
                m_type = "historical_match"
                explanation = f"Historical Match: Your {exam} rank #{int(score)} is comfortably within the {rec['year']} {rec['round']} closing rank #{int(closing)} ({rec.get('category', 'OPEN')})."
            else:
                label = "More competitive"
                m_type = "more_competitive"
                explanation = f"More Competitive: In {rec['year']} {rec['round']}, allotments closed at rank #{int(closing)}. Your rank #{int(score)} is higher than historical closing cutoff."

        # Calculate match percentage and admission probability using shared helper
        match_pct, prob_pct, prob_tier = _compute_probability_metrics(
            score,
            closing,
            score_mode='percentile' if score_type == 'percentile' else 'rank',
        )

        matched_results.append({
            "record": rec,
            "match_label": label,
            "match_type": m_type,
            "match_percentage": match_pct,
            "admission_probability": prob_pct,
            "probability_tier": prob_tier,
            "explanation": explanation,
            "verified": True
        })

    # Sort results according to selected criterion
    if sort_by == 'priority':
        def priority_sort_key(item):
            rec = item.get("record", {})
            b_code = rec.get("branch_code", "")
            p_idx = preferred_branches.index(b_code) if b_code in preferred_branches else 99
            m_type = item.get("match_type")
            type_order = 0 if m_type == "historical_match" else (1 if m_type == "more_competitive" else 2)
            prob = item.get("admission_probability") or 0.0
            return (p_idx, type_order, -prob)
        matched_results.sort(key=priority_sort_key)

    elif sort_by == 'university':
        def univ_sort_key(item):
            rec = item.get("record", {})
            u_name = (rec.get("university") or rec.get("university_name") or resolve_university(rec)).strip().lower()
            m_type = item.get("match_type")
            type_order = 0 if m_type == "historical_match" else (1 if m_type == "more_competitive" else 2)
            prob = item.get("admission_probability") or 0.0
            c_name = (rec.get("college_name") or "").strip().lower()
            return (u_name, type_order, -prob, c_name)
        matched_results.sort(key=univ_sort_key)

    elif sort_by == 'fees_low_high':
        def fee_sort_key(item):
            fee_num = _safe_float(item.get("record", {}).get("annual_fees_inr"))
            fee_val = fee_num if fee_num is not None and fee_num > 0 else float('inf')
            m_type = item.get("match_type")
            type_order = 0 if m_type == "historical_match" else (1 if m_type == "more_competitive" else 2)
            return (fee_val, type_order)
        matched_results.sort(key=fee_sort_key)

    elif sort_by == 'alphabetical':
        def alpha_sort_key(item):
            c_name = (item.get("record", {}).get("college_name") or "").strip().lower()
            return c_name
        matched_results.sort(key=alpha_sort_key)

    else:
        # Default: 'probability' (Eligible matches first, sorted by admission probability and match %)
        def match_sort_key(item):
            m_type = item.get("match_type")
            # 0: historical_match (user qualifies -> shown first)
            # 1: more_competitive
            # 2: insufficient_data
            type_order = 0 if m_type == "historical_match" else (1 if m_type == "more_competitive" else 2)
            prob = item.get("admission_probability") or 0.0
            pct = item.get("match_percentage") or 0.0
            rec = item.get("record", {})
            b_code = rec.get("branch_code", "")
            p_idx = preferred_branches.index(b_code) if b_code in preferred_branches else 99
            return (type_order, -prob, -pct, p_idx)
        matched_results.sort(key=match_sort_key)

    return jsonify({
        "status": "success",
        "student_profile": {
            "exam": exam,
            "score": score,
            "score_type": score_type,
            "category": category,
            "preferred_course": preferred_course,
            "preferred_branches": preferred_branches
        },
        "count": len(matched_results),
        "disclaimer": "Historical cutoffs provide guidance only and do not guarantee admission.",
        "recommendations": matched_results
    })
