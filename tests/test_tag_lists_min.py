"""Listy tagow bez drobnicy (prosba Jana 18.11.2026)."""
from __future__ import annotations


def test_tag_lists_skip_tiny_tags():
    # Prosba Jana 18.11.2026: listy tagow bez drobnicy (312 tys. z 333 tys. ma mniej niz 5 scen).
    from app.api import taxonomies as tx

    seen = []

    class FakeSession:
        def execute(self, stmt):
            seen.append(str(stmt.compile(compile_kwargs={"literal_binds": True})))

            class R:
                def scalars(self):
                    return self

                def all(self):
                    return []

                def scalar_one(self):
                    return 0

            return R()

        def scalar(self, stmt):
            seen.append(str(stmt.compile(compile_kwargs={"literal_binds": True})))
            return 0

    tx.list_tags(session=FakeSession(), q="big", order="popular", page=1, per_page=50,
                 min_scenes=None, for_movies=False, only_with_content=True, vertical=None)
    assert any("scene_count >= 20" in s for s in seen)
    seen.clear()
    tx.list_tags(session=FakeSession(), q="big", order="popular", page=1, per_page=50,
                 min_scenes=None, for_movies=False, only_with_content=False, vertical=None)
    assert not any(">= 20" in s for s in seen)
