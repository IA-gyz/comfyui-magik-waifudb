"""
Unit tests for the Magik WaifuDB backend (magik_waifudb.py).

These run without a ComfyUI install: comfy_api and server are stubbed via
sys.modules (same conventions as comfyui-magik-metadata-extract/tests and
comfyui-magik-data-nodes/tests), and the pack directory — its name contains
hyphens, so it cannot be imported by name — is loaded as a synthetic package.

Database-backed tests use a small temporary SQLite fixture instead of the
28 MB production database. Thumbnail-resize tests use Pillow-generated
images in a temp directory and are skipped when Pillow is unavailable.

Route handlers (HTTP layer) are not exercised here; the pure query builders,
prompt builders, schema checks, picture resolution and node execution are.

    .dev-comfyui/dev-venv/bin/python comfyui-magik-waifudb/tests/test_waifudb.py
"""

import importlib
import os
import sqlite3
import sys
import tempfile
import types
import unittest


# ---------------------------------------------------------------------------
# ComfyUI stubs — must be installed before the pack module is imported.
# ---------------------------------------------------------------------------

class _RouteTable:
    def __init__(self):
        self.registered = []

    def _decorator(self, method, path):
        def deco(fn):
            self.registered.append((method, path, fn.__name__))
            return fn
        return deco

    def get(self, path):
        return self._decorator("GET", path)

    def post(self, path):
        return self._decorator("POST", path)


class _PromptServerInstance:
    def __init__(self):
        self.routes = _RouteTable()
        self.magik_waifudb_random_character = None
        self.magik_waifudb_character_picture = None


class PromptServer:
    instance = _PromptServerInstance()


def install_stubs():
    server_stub = types.ModuleType("server")
    server_stub.PromptServer = PromptServer

    comfy_api = types.ModuleType("comfy_api")
    latest = types.ModuleType("comfy_api.latest")
    io_stub = types.ModuleType("comfy_api.latest.io")

    class ComfyNode:
        pass

    class Schema:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class NodeOutput:
        def __init__(self, *outputs):
            self.outputs = outputs

    def _field_type(type_name):
        class _T:
            @staticmethod
            def Input(name, **kwargs):
                return {"type": type_name, "name": name, **kwargs}

            @staticmethod
            def Output(name, **kwargs):
                return {"type": type_name, "name": name, **kwargs}
        return _T

    io_stub.String = _field_type("STRING")
    io_stub.Combo = _field_type("COMBO")
    io_stub.Int = _field_type("INT")
    io_stub.Schema = Schema
    io_stub.NodeOutput = NodeOutput
    io_stub.ComfyNode = ComfyNode

    class ComfyExtension:
        pass

    latest.io = io_stub
    latest.ComfyExtension = ComfyExtension
    comfy_api.latest = latest

    sys.modules["server"] = server_stub
    sys.modules["comfy_api"] = comfy_api
    sys.modules["comfy_api.latest"] = latest
    sys.modules["comfy_api.latest.io"] = io_stub


install_stubs()

PACK_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pkg = types.ModuleType("magik_waifudb_pkg")
pkg.__path__ = [PACK_DIR]
sys.modules["magik_waifudb_pkg"] = pkg
m = importlib.import_module("magik_waifudb_pkg.magik_waifudb")


# ---------------------------------------------------------------------------
# Fixture database
# ---------------------------------------------------------------------------

FIXTURE_CHARACTERS = [
    # char_id, original_input, danbooru_tag, post_count, breast, eyes,
    # hair1, hair2, styles(4), thumbnail_path
    (1, "alice blue", "alice_blue", 100, "small breasts", "blue eyes",
     "blond hair", None, ("long hair", "twintails", None, None),
     "/thumbs/00000-alice blue-.webp"),
    (2, "bob red", "bob_red", 50, "large breasts", "red eyes",
     "red hair", "pink hair", ("short hair", None, None, None),
     "/thumbs/00001-bob red-.webp"),
    (3, "alice clone", "alice_blue", 10, "small breasts", "green eyes",
     "blond hair", None, ("long hair", None, None, None),
     "/thumbs/00002-alice clone-.webp"),
]

FIXTURE_TRAITS = [
    # trait_id, category, name  — assigned to (char_id) pairs below
    (1, "clothing", "school uniform"),
    (2, "clothing", "dress"),
    (3, "accessory", "ribbon"),
    (4, "other", "hat"),
]
FIXTURE_CHARACTER_TRAITS = [
    (1, 1), (1, 3), (2, 2), (2, 4), (3, 2),
]


def build_fixture_db(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE characters (
            char_id INTEGER PRIMARY KEY,
            original_input TEXT, danbooru_tag TEXT, post_count INTEGER,
            breast_size TEXT, eye_color TEXT,
            hair_color_1 TEXT, hair_color_2 TEXT,
            hairstyle_1 TEXT, hairstyle_2 TEXT, hairstyle_3 TEXT, hairstyle_4 TEXT,
            thumbnail_path TEXT, nl_girl_description TEXT, nl_clothing TEXT
        );
        CREATE TABLE series (series_id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE traits (trait_id INTEGER PRIMARY KEY, category TEXT, name TEXT);
        CREATE TABLE character_series (char_id INTEGER, series_id INTEGER);
        CREATE TABLE character_traits (char_id INTEGER, trait_id INTEGER);
        CREATE VIRTUAL TABLE characters_fts USING fts5(
            original_input, danbooru_tag,
            content=characters, content_rowid=char_id,
            tokenize='trigram'
        );
    """)
    for (cid, oi, dt, pc, br, ec, h1, h2, styles, thumb) in FIXTURE_CHARACTERS:
        conn.execute(
            "INSERT INTO characters (char_id, original_input, danbooru_tag,"
            " post_count, breast_size, eye_color, hair_color_1, hair_color_2,"
            " hairstyle_1, hairstyle_2, hairstyle_3, hairstyle_4,"
            " thumbnail_path, nl_girl_description, nl_clothing)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, oi, dt, pc, br, ec, h1, h2, styles[0], styles[1],
             styles[2], styles[3], thumb, f"{oi} description", "nl cloth"))
        conn.execute(
            "INSERT INTO characters_fts (rowid, original_input, danbooru_tag)"
            " VALUES (?,?,?)", (cid, oi, dt))
    for tid, cat, name in FIXTURE_TRAITS:
        conn.execute("INSERT INTO traits VALUES (?,?,?)", (tid, cat, name))
    for cid, tid in FIXTURE_CHARACTER_TRAITS:
        conn.execute("INSERT INTO character_traits VALUES (?,?)", (cid, tid))
    conn.execute("INSERT INTO series VALUES (1, 'fixture series')")
    conn.execute("INSERT INTO character_series VALUES (1, 1), (2, 1)")
    conn.commit()
    conn.close()


class DbTestCase(unittest.TestCase):
    """Base class pointing the module at a temporary fixture database."""

    def setUp(self):
        self._real_db_path = m.DB_PATH
        self._real_signature = m._SCHEMA_SIGNATURE
        self._real_schema_ok = m.DB_SCHEMA_OK
        fd, self.db_path = tempfile.mkstemp(suffix=".sqlite")
        os.close(fd)
        os.unlink(self.db_path)  # created by build_fixture_db
        build_fixture_db(self.db_path)
        m.DB_PATH = self.db_path
        m._SCHEMA_SIGNATURE = None  # force schema_ready() to re-check
        m.DB_SCHEMA_OK = False

    def tearDown(self):
        m.DB_PATH = self._real_db_path
        m._SCHEMA_SIGNATURE = self._real_signature
        m.DB_SCHEMA_OK = self._real_schema_ok
        try:
            os.unlink(self.db_path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

class TestPureHelpers(unittest.TestCase):
    def test_fts5_escape(self):
        self.assertEqual(m.fts5_escape("abc"), '"abc"')
        self.assertEqual(m.fts5_escape('a"b'), '"a""b"')
        self.assertEqual(m.fts5_escape(""), '""')
        # Special FTS syntax stays literal inside the quoted phrase.
        self.assertEqual(m.fts5_escape("a OR b"), '"a OR b"')

    def test_assemble_char_split_and_defaults(self):
        c = {"char_id": 7, "original_input": "x", "danbooru_tag": "x",
             "breast_size": None, "eye_color": None, "hair_color_1": None,
             "hair_color_2": None, "hairstyle_1": None, "hairstyle_2": None,
             "hairstyle_3": None, "hairstyle_4": None,
             "thumbnail_path": None, "post_count": 0}
        cats = {"clothing": ["a", "b", "c", "d", "e"],
                "accessory": ["ribbon"], "other": []}
        out = m.assemble_char(c, cats)
        self.assertEqual(out["char_id"], "7")
        self.assertEqual(out["common_outfits"], "a, b, c")
        self.assertEqual(out["clothing_pieces"], "d, e")
        self.assertEqual(out["clothing_accessories"], "ribbon")
        self.assertEqual(out["others"], "")
        self.assertEqual(out["breast_size"], "")
        self.assertEqual(out["thumbnail_path"], "")

    def test_assemble_char_empty_categories(self):
        c = {"char_id": 1, "original_input": "", "danbooru_tag": "",
             "breast_size": "", "eye_color": "", "hair_color_1": "",
             "hair_color_2": "", "hairstyle_1": "", "hairstyle_2": "",
             "hairstyle_3": "", "hairstyle_4": "", "thumbnail_path": ""}
        out = m.assemble_char(c, {})
        self.assertEqual(out["common_outfits"], "")
        self.assertEqual(out["clothing_pieces"], "")

    def test_build_character_prompt_order_dedup_escape(self):
        char = {
            "danbooru_tag": "alice_blue",
            "breast_size": "small breasts",
            "eye_color": "blue eyes",
            "hair_color_1": "blond hair",
            "hair_color_2": "pink hair",
            "hairstyle_1": "long hair",
            "hairstyle_2": "twintails",
            "hairstyle_3": "",
            "hairstyle_4": "",
            "common_outfits": "school uniform, long hair",
            "clothing_pieces": "",
            "clothing_accessories": "ribbon",
            "others": "",
        }
        out = m.build_character_prompt(char)
        tags = [t.strip() for t in out.split(",")]
        self.assertEqual(tags[0], "alice blue")  # underscores -> spaces
        self.assertIn("small breasts", tags)
        # 'long hair' appears twice in the source; must appear once.
        self.assertEqual(tags.count("long hair"), 1)
        # hair_color_2 only included for multicolored hair.
        self.assertNotIn("pink hair", tags)

    def test_build_character_prompt_multicolored_includes_second_color(self):
        char = {
            "danbooru_tag": "x", "breast_size": "", "eye_color": "",
            "hair_color_1": "blond hair", "hair_color_2": "pink hair",
            "hairstyle_1": "multicolored hair", "hairstyle_2": "",
            "hairstyle_3": "", "hairstyle_4": "",
            "common_outfits": "", "clothing_pieces": "",
            "clothing_accessories": "", "others": "",
        }
        tags = [t.strip() for t in m.build_character_prompt(char).split(",")]
        self.assertIn("pink hair", tags)

    def test_build_character_prompt_parentheses_escaped(self):
        char = {
            "danbooru_tag": "kurando (bombergirl)", "breast_size": "",
            "eye_color": "", "hair_color_1": "", "hair_color_2": "",
            "hairstyle_1": "", "hairstyle_2": "", "hairstyle_3": "",
            "hairstyle_4": "", "common_outfits": "", "clothing_pieces": "",
            "clothing_accessories": "", "others": "",
        }
        out = m.build_character_prompt(char)
        self.assertIn("kurando \\(bombergirl\\)", out)

    def test_build_character_prompt_drops_short_hair_with_long_hair(self):
        char = {
            "danbooru_tag": "x", "breast_size": "", "eye_color": "",
            "hair_color_1": "", "hair_color_2": "",
            "hairstyle_1": "long hair", "hairstyle_2": "short hair",
            "hairstyle_3": "", "hairstyle_4": "",
            "common_outfits": "", "clothing_pieces": "",
            "clothing_accessories": "", "others": "",
        }
        out = m.build_character_prompt(char)
        self.assertIn("long hair", out)
        self.assertNotIn("short hair", out)

    def test_face_prompt_database_mode(self):
        prompt = ("alice blue, blue eyes, long hair, dress, "
                  "large breasts, unknown widget tag")
        out = m.build_face_prompt(prompt, ["alice blue"])
        self.assertEqual(out, "alice blue, blue eyes, long hair")

    def test_face_prompt_manual_mode_first_tag_is_identity(self):
        out = m.build_face_prompt("alice blue, blue eyes, dress")
        self.assertEqual(out, "alice blue, blue eyes")

    def test_face_prompt_manual_mode_clothing_first_tag_not_identity(self):
        # First tag is recognizably clothing -> not kept as identity,
        # but 'long hair' still matches face vocabulary.
        out = m.build_face_prompt("school uniform, long hair")
        self.assertEqual(out, "long hair")

    def test_face_prompt_excludes_non_head_hair(self):
        out = m.build_face_prompt("alice blue, pubic hair, long hair",
                                  ["alice blue"])
        self.assertEqual(out, "alice blue, long hair")

    def test_face_prompt_multiple_blocks_and_dedup(self):
        prompt = ("alice blue, blue eyes, blue eyes\n\n"
                  "bob red, red eyes, dress")
        out = m.build_face_prompt(prompt, ["alice blue", "bob red"])
        self.assertEqual(out, "alice blue, blue eyes,\n\nbob red, red eyes")

    def test_face_prompt_empty(self):
        self.assertEqual(m.build_face_prompt(""), "")
        self.assertEqual(m.build_face_prompt(None), "")


class TestRandomFilterQuery(unittest.TestCase):
    def test_no_filters(self):
        where, params = m.random_filter_query()
        self.assertEqual((where, params), ("1", []))

    def test_invalid_filters(self):
        with self.assertRaises(ValueError):
            m.random_filter_query("all")
        with self.assertRaises(ValueError):
            m.random_filter_query({"series": 5})
        with self.assertRaises(ValueError):
            m.random_filter_query({"pool": "everybody"})
        with self.assertRaises(ValueError):
            m.random_filter_query({"pool": "favorites", "ids": "1,2"})
        with self.assertRaises(ValueError):
            m.random_filter_query({"pool": "favorites", "ids": [1]})

    def test_empty_favorite_pool_matches_nothing(self):
        where, params = m.random_filter_query({"pool": "favorites", "ids": []})
        self.assertEqual((where, params), ("0", []))

    def test_scalar_filters_bind_parameters(self):
        where, params = m.random_filter_query({
            "series": "fixture series",
            "breast_size": "large breasts",
            "eye_color": "blue eyes",
            "hair_color": "pink hair",
            "hairstyle": "twintails",
        })
        self.assertIn("s.name = ?", where)
        self.assertIn("c.breast_size = ?", where)
        self.assertIn("c.eye_color = ?", where)
        self.assertIn("c.hair_color_1 = ? OR c.hair_color_2 = ?", where)
        self.assertEqual(where.count("c.hairstyle_"), 4)
        self.assertEqual(params, ["fixture series", "large breasts",
                                  "blue eyes", "pink hair", "pink hair",
                                  "twintails", "twintails", "twintails",
                                  "twintails"])


# ---------------------------------------------------------------------------
# Database-backed behaviour (fixture database)
# ---------------------------------------------------------------------------

class TestSchema(DbTestCase):
    def test_valid_fixture_schema_is_ready(self):
        self.assertTrue(m.schema_ready())

    def test_missing_table_is_not_ready(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("DROP TABLE characters_fts")
        conn.commit()
        conn.close()
        # Force the signature check to notice the change.
        m._SCHEMA_SIGNATURE = None
        self.assertFalse(m.schema_ready())

    def test_missing_database_file(self):
        m.DB_PATH = os.path.join(self.db_path, "does_not_exist.sqlite")
        self.assertFalse(m.schema_ready())
        with self.assertRaises(RuntimeError):
            m.get_db_connection()


class TestCharacterLookup(DbTestCase):
    def test_by_index_order_and_content(self):
        self.assertTrue(m.schema_ready())
        char = m.get_character_by_index(0)
        self.assertEqual(char["char_id"], "1")
        self.assertEqual(char["original_input"], "alice blue")
        # Tier-2 traits are assembled: char 1 has clothing + accessory.
        self.assertEqual(char["common_outfits"], "school uniform")
        self.assertEqual(char["clothing_accessories"], "ribbon")

    def test_by_index_out_of_range(self):
        m.schema_ready()
        with self.assertRaises(ValueError) as ctx:
            m.get_character_by_index(99)
        self.assertIn(str(len(FIXTURE_CHARACTERS)), str(ctx.exception))

    def test_by_index_invalid_types(self):
        m.schema_ready()
        for bad in (-1, True, 1.5, "0", None):
            with self.assertRaises(ValueError):
                m.get_character_by_index(bad)

    def test_lookup_picture_unique(self):
        m.schema_ready()
        # 'bob_red' danbooru tag matches exactly one character.
        self.assertEqual(m.lookup_character_picture("bob red"), "2")
        self.assertEqual(m.lookup_character_picture("bob_red"), "2")

    def test_lookup_picture_ambiguous_returns_none(self):
        m.schema_ready()
        # Both char 1 and char 3 carry danbooru_tag 'alice_blue'.
        self.assertIsNone(m.lookup_character_picture("alice blue"))

    def test_lookup_picture_missing(self):
        m.schema_ready()
        self.assertIsNone(m.lookup_character_picture("nobody here"))
        self.assertIsNone(m.lookup_character_picture(""))
        self.assertIsNone(m.lookup_character_picture(None))


class TestRandomSelection(DbTestCase):
    def test_random_without_filters(self):
        m.schema_ready()
        char = m.get_random_character()
        self.assertIn(char["char_id"], {"1", "2", "3"})

    def test_random_with_filters(self):
        m.schema_ready()
        char = m.get_random_character({"breast_size": "large breasts"})
        self.assertEqual(char["char_id"], "2")

    def test_random_hair_color_matches_second_slot(self):
        m.schema_ready()
        char = m.get_random_character({"hair_color": "pink hair"})
        self.assertEqual(char["char_id"], "2")

    def test_random_favorites_pool(self):
        m.schema_ready()
        char = m.get_random_character({"pool": "favorites", "ids": ["2"]})
        self.assertEqual(char["char_id"], "2")

    def test_random_no_match_raises(self):
        m.schema_ready()
        with self.assertRaises(RuntimeError):
            m.get_random_character({"breast_size": "gigantic"})
        with self.assertRaises(RuntimeError):
            m.get_random_character({"pool": "favorites", "ids": []})

    def test_count_random_characters(self):
        m.schema_ready()
        self.assertEqual(m.count_random_characters(), 3)
        self.assertEqual(
            m.count_random_characters({"eye_color": "blue eyes"}), 1)
        self.assertEqual(
            m.count_random_characters({"pool": "favorites",
                                       "ids": ["1", "3"]}), 2)


class TestNode(DbTestCase):
    def test_schema_contract(self):
        schema = m.WaifuDBNode.define_schema().kwargs
        self.assertEqual(schema["node_id"], "Magik.WaifuDB")
        self.assertEqual(schema["display_name"], "WaifuDB")
        self.assertEqual(schema["category"], "Magik/Tool")
        inputs = {f["name"]: f for f in schema["inputs"]}
        self.assertEqual(set(inputs), {"character_tags", "character_nl",
                                       "export_format", "index_override"})
        self.assertEqual(inputs["export_format"]["options"],
                         ["tags", "nl", "both"])
        outputs = {f["name"] for f in schema["outputs"]}
        self.assertEqual(outputs, {"prompt_tags", "face_prompt"})

    def test_execute_passthrough_tags(self):
        out = m.WaifuDBNode.execute(character_tags="alice blue, blue eyes",
                                    character_nl="", export_format="tags")
        self.assertEqual(out.outputs[0], "alice blue, blue eyes")
        # Manual mode: first tag kept as identity, face words kept.
        self.assertEqual(out.outputs[1], "alice blue, blue eyes")

    def test_execute_export_formats(self):
        out = m.WaifuDBNode.execute(character_tags="tags here",
                                    character_nl="prose here",
                                    export_format="nl")
        self.assertEqual(out.outputs[0], "prose here")
        out = m.WaifuDBNode.execute(character_tags="tags here",
                                    character_nl="prose here",
                                    export_format="both")
        self.assertEqual(out.outputs[0], "tags here\nprose here")

    def test_execute_invalid_format(self):
        with self.assertRaises(ValueError):
            m.WaifuDBNode.execute(character_tags="x", export_format="xml")

    def test_execute_index_override(self):
        m.schema_ready()
        out = m.WaifuDBNode.execute(character_tags="ignored",
                                    character_nl="",
                                    export_format="tags",
                                    index_override=0)
        prompt = out.outputs[0]
        self.assertIn("alice blue", prompt)
        self.assertIn("school uniform", prompt)  # tier-2 clothing trait
        # Face prompt keeps identity + face tags only.
        self.assertIn("alice blue", out.outputs[1])
        self.assertNotIn("school uniform", out.outputs[1])

    def test_execute_index_override_out_of_range(self):
        m.schema_ready()
        with self.assertRaises(ValueError):
            m.WaifuDBNode.execute(character_tags="x", index_override=99)


class TestPictureResolution(DbTestCase):
    def setUp(self):
        super().setUp()
        self.pic_dir = tempfile.mkdtemp()

    def tearDown(self):
        super().tearDown()
        import shutil
        shutil.rmtree(self.pic_dir, ignore_errors=True)

    def _touch(self, name):
        path = os.path.join(self.pic_dir, name)
        with open(path, "wb") as f:
            f.write(b"x")
        return path

    def test_exact_match(self):
        p = self._touch("00000-alice blue-.webp")
        self.assertEqual(
            m.resolve_relocated_picture(p, self.pic_dir), p)

    def test_normalized_fallback(self):
        # The database stores literal escaped parentheses; the fallback
        # must match the unescaped spelling on disk (and vice versa).
        self._touch("00001-alice (blue)-.webp")
        got = m.resolve_relocated_picture(
            "/x/00001-alice \\(blue\\)-.webp", self.pic_dir)
        self.assertEqual(got, os.path.join(self.pic_dir,
                                           "00001-alice (blue)-.webp"))

    def test_normalized_fallback_underscores(self):
        self._touch("00001-alice blue-.webp")
        got = m.resolve_relocated_picture(
            "/x/00001-alice_blue-.webp", self.pic_dir)
        self.assertEqual(got, os.path.join(self.pic_dir,
                                           "00001-alice blue-.webp"))

    def test_numeric_prefix_fallback(self):
        self._touch("00002-actual name-.webp")
        got = m.resolve_relocated_picture(
            "/x/00002-mystery-.webp", self.pic_dir)
        self.assertEqual(got, os.path.join(self.pic_dir,
                                           "00002-actual name-.webp"))

    def test_no_match_returns_none(self):
        self._touch("other.png")
        self.assertIsNone(
            m.resolve_relocated_picture("/x/00003-mystery-.webp",
                                        self.pic_dir))

    def test_missing_directory_returns_none(self):
        self.assertIsNone(m.resolve_relocated_picture(
            "/x/anything.webp", os.path.join(self.pic_dir, "nope")))


class TestPicturePathResolution(DbTestCase):
    """Bundled pack assets win; stored paths and relocation stay as fallbacks."""

    def setUp(self):
        super().setUp()
        self.assets_dir = tempfile.mkdtemp()
        self._real_assets = m.ASSETS_THUMBS_DIR
        self._real_thumbs_root = m.THUMBS_ROOT
        m.ASSETS_THUMBS_DIR = self.assets_dir
        # Isolate the relocation fallback from any real host directory.
        m.THUMBS_ROOT = os.path.join(self.assets_dir, "no-such-dir")

    def tearDown(self):
        m.ASSETS_THUMBS_DIR = self._real_assets
        m.THUMBS_ROOT = self._real_thumbs_root
        import shutil
        shutil.rmtree(self.assets_dir, ignore_errors=True)
        super().tearDown()

    def _bundle(self, name, data=b"bundled"):
        path = os.path.join(self.assets_dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_bundled_asset_wins_over_missing_stored_path(self):
        stored = "/nonexistent-host/00000-alice blue-.webp"
        bundled = self._bundle("00000-alice blue-.webp")
        self.assertEqual(m.resolve_pack_picture(stored), bundled)
        self.assertEqual(m.resolve_picture_path(stored), bundled)

    def test_stored_path_used_when_no_asset(self):
        stored = self.db_path + ".stored.webp"
        with open(stored, "wb") as f:
            f.write(b"stored")
        try:
            self.assertEqual(m.resolve_picture_path(stored), stored)
        finally:
            os.unlink(stored)

    def test_relocated_fallback_still_available(self):
        target_dir = tempfile.mkdtemp()
        try:
            with open(os.path.join(target_dir, "00000-alice blue-.webp"), "wb") as f:
                f.write(b"relocated")
            got = m.resolve_relocated_picture("/nonexistent/00000-alice blue-.webp",
                                              target_dir)
            self.assertEqual(got, os.path.join(target_dir, "00000-alice blue-.webp"))
        finally:
            import shutil
            shutil.rmtree(target_dir, ignore_errors=True)

    def test_all_sources_missing_returns_none(self):
        self.assertIsNone(m.resolve_picture_path("/nonexistent/00000-alice blue-.webp"))

    def test_empty_path(self):
        self.assertIsNone(m.resolve_pack_picture(""))
        self.assertIsNone(m.resolve_pack_picture(None))
        self.assertIsNone(m.resolve_picture_path(""))
        self.assertIsNone(m.resolve_picture_path(None))

    def test_thumbnail_route_serves_bundled_asset(self):
        import asyncio
        self._bundle("00000-alice blue-.webp", b"fake-image-bytes")
        request = types.SimpleNamespace(query={}, match_info={"char_id": "1"})
        response = asyncio.run(m.get_thumbnail(request))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body, b"fake-image-bytes")
        self.assertEqual(response.content_type, "image/webp")

    def test_thumbnail_route_404_when_unresolvable(self):
        import asyncio
        request = types.SimpleNamespace(query={}, match_info={"char_id": "1"})
        response = asyncio.run(m.get_thumbnail(request))
        self.assertEqual(response.status, 404)


class TestThumbnailResize(DbTestCase):
    def test_small_and_preview_produce_webp(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not available")
        src = os.path.join(self.db_path + ".src.png")
        Image.new("RGBA", (800, 600), (255, 0, 0, 255)).save(src)
        try:
            stat = os.stat(src)
            data = m._resized_picture(src, stat.st_mtime_ns, stat.st_size,
                                      "small")
            self.assertTrue(data.startswith(b"RIFF"))
            self.assertIn(b"WEBP", data[:16])
            with Image.open(__import__("io").BytesIO(data)) as img:
                self.assertLessEqual(img.width, 240)
                self.assertLessEqual(img.height, 102)
        finally:
            os.unlink(src)


class TestRegistration(unittest.TestCase):
    def test_providers_registered_on_prompt_server(self):
        self.assertIs(PromptServer.instance.magik_waifudb_random_character,
                      m.get_random_character)
        self.assertIs(PromptServer.instance.magik_waifudb_character_picture,
                      m.lookup_character_picture)

    def test_routes_registered(self):
        registered = {(method, path)
                      for method, path, _ in
                      PromptServer.instance.routes.registered}
        expected = {
            ("POST", "/custom_character_search/random_count"),
            ("GET", "/custom_character_search/filters"),
            ("GET", "/custom_character_search/series_chars"),
            ("GET", "/custom_character_search/char_search"),
            ("GET", "/custom_character_search/trait_filter"),
            ("POST", "/custom_character_search/char_update"),
            ("GET", "/custom_character_search/thumbnail/{char_id}"),
            ("GET", "/custom_character_search/auto_25"),
        }
        self.assertEqual(registered, expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)