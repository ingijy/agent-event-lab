"""Map only host-approved display details. No identifiers or assignment decisions."""
from eventlab.hub import Feed


def visible_record(raw, *approved_details):
    """Every part must be approved for all enabled delivery purposes for this user."""
    parts = (raw["summary"], *approved_details)
    if any(type(part) is not str or not part.strip() or not part.isprintable() for part in parts):
        raise ValueError("展示字段须为单行可见文字")
    return {"version": raw["rev"], "text": " · ".join(parts),
            "participants": raw["members"], "completed_by": raw["signed"]}


def bind(person, snapshots):
    """Bind one person's local snapshots. Replace the whole (record, grants) pair."""
    def permit(who, key, version, purpose):
        pair = snapshots.get(key)
        return (who == person and pair is not None and pair[0]["version"] == version
                and purpose in pair[1] and purpose in {"read", "push", "invalidate"})
    return Feed(lambda key: snapshots[key][0], permit)
