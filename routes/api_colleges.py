from flask import Blueprint, request, jsonify
from database import db

colleges_bp = Blueprint('colleges_bp', __name__, url_prefix='/api')


@colleges_bp.route('/institutes', methods=['GET'])
def list_institutes():
    """
    List published institutes with optional district, type, and keyword search filters.
    Enforces Row Level Security: only published institutes (is_published = true) are visible.
    """
    district = request.args.get('district', '').strip() or None
    institute_type = request.args.get('type', '').strip() or None
    search = request.args.get('q', '').strip() or request.args.get('search', '').strip() or None

    institutes = db.get_institutes(
        district=district,
        institute_type=institute_type,
        search=search,
        published_only=True
    )

    # Enrich with batched summary counts (eliminates N+1 per-institute queries)
    counts = db.get_institute_summary_counts(published_only=True)
    enriched = []
    for inst in institutes:
        inst_id = str(inst.get("id") or "")
        item = dict(inst)
        item["contacts_count"] = counts["contacts"].get(inst_id, 0)
        item["courses_count"] = counts["courses"].get(inst_id, 0)
        item["amenities_count"] = counts["amenities"].get(inst_id, 0)
        enriched.append(item)

    return jsonify({
        "status": "success",
        "count": len(enriched),
        "data": enriched
    }), 200


@colleges_bp.route('/institutes/<institute_id>', methods=['GET'])
def get_institute(institute_id):
    """
    Retrieve comprehensive normalized relational profile for an institute:
    College -> Courses -> Cutoffs / Fees
    Contacts, placements, facilities, and source provenance.
    Enforces publication gating: unpublished institutes return 404 to public visitors.
    """
    profile = db.get_institute_details(institute_id, published_only=True)
    if not profile:
        return jsonify({
            "status": "error",
            "message": f"Institute '{institute_id}' not found or has not yet been published by an administrator."
        }), 404

    return jsonify({
        "status": "success",
        "data": profile
    }), 200


@colleges_bp.route('/courses', methods=['GET'])
def list_courses():
    """
    List published courses filtered by institute, admission route, or academic year.
    Crucial: admission_route (BTECH_FIRST_YEAR, BTECH_DSY, DIPLOMA_AFTER_SSC) is segregated from cutoffs.seat_pool.
    """
    institute_id = request.args.get('institute_id', '').strip() or None
    admission_route = request.args.get('route', '').strip() or request.args.get('admission_route', '').strip() or None
    academic_year = request.args.get('academic_year', '').strip() or None

    courses = db.get_courses(
        institute_id=institute_id,
        admission_route=admission_route,
        academic_year=academic_year,
        published_only=True
    )

    # Attach parent institute basic info for each course in O(1) per course
    inst_map = {str(i.get("id")): i for i in db.get_institutes(published_only=True) if i.get("id")}
    enriched = []
    for c in courses:
        item = dict(c)
        inst = inst_map.get(str(c.get("institute_id")))
        if inst:
            item["institute_code"] = inst.get("institute_code")
            item["institute_name"] = inst.get("institute_name")
            item["district"] = inst.get("district")
        enriched.append(item)

    return jsonify({
        "status": "success",
        "count": len(enriched),
        "data": enriched
    }), 200


@colleges_bp.route('/amenities', methods=['GET'])
def list_amenities():
    """Retrieve master catalog of campus amenities and academic infrastructure."""
    amenities = db.get_amenities()
    return jsonify({
        "status": "success",
        "count": len(amenities),
        "data": amenities
    }), 200


@colleges_bp.route('/sources', methods=['GET'])
def list_sources():
    """
    Retrieve verified official source documents retaining origin, checked date, and URL.
    Only administrator-verified sources (verified = true) are displayed.
    """
    sources = db.get_source_documents(verified_only=True)
    return jsonify({
        "status": "success",
        "count": len(sources),
        "data": sources
    }), 200


@colleges_bp.route('/branches', methods=['GET'])
def list_branches():
    """
    Retrieve all distinct academic branches saved across published courses.
    Includes course counts, degree programs, cluster tags, and descriptions.
    """
    program = request.args.get('program', '').strip() or None
    branches = db.get_branches(program=program)
    return jsonify({
        "status": "success",
        "count": len(branches),
        "data": branches
    }), 200

