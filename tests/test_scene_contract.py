from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SCENE_PROTO = ROOT / "geospatial" / "v1" / "scene_service.proto"
GOLDEN = ROOT / "conformance" / "golden"

SCENE_GOLDENS = (
    "scene_list_scenes_request.json",
    "scene_list_scenes_response.json",
    "scene_get_scene_request.json",
    "scene_get_scene_response.json",
    "scene_get_scene_unclassified_request.json",
    "scene_get_scene_unclassified_response.json",
    "scene_resolve_request.json",
    "scene_resolve_public_http_response.json",
    "scene_resolve_protected_http_response.json",
    "scene_resolve_copc_http_response.json",
    "scene_resolve_quantized_mesh_response.json",
    "scene_resolve_grpc_native_response.json",
    "scene_resolve_grpc_web_response.json",
    "tile_get_tile_request.json",
    "tile_get_tile_response.json",
)

FORBIDDEN_CREDENTIAL_KEYS = frozenset({
    "token",
    "accessToken",
    "bearerToken",
    "apiKey",
    "cookie",
    "authorization",
    "signature",
    "expiresAt",
})


def _load_golden(name: str) -> dict:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def _enum_members(enum_name: str) -> list[str]:
    text = SCENE_PROTO.read_text(encoding="utf-8")
    match = re.search(rf"enum\s+{enum_name}\s*\{{([^}}]+)\}}", text)
    if match is None:
        raise AssertionError(f"enum {enum_name} not found")
    return re.findall(r"^\s*([A-Z][A-Z0-9_]+)\s*=\s*\d+;", match.group(1), re.MULTILINE)


def _collect_keys_and_uris(node: object) -> tuple[list[str], list[str]]:
    if isinstance(node, dict):
        keys: list[str] = []
        uris: list[str] = []
        for key, value in node.items():
            keys.append(key)
            child_keys, child_uris = _collect_keys_and_uris(value)
            keys.extend(child_keys)
            uris.extend(child_uris)
        return keys, uris
    if isinstance(node, list):
        keys = []
        uris = []
        for item in node:
            child_keys, child_uris = _collect_keys_and_uris(item)
            keys.extend(child_keys)
            uris.extend(child_uris)
        return keys, uris
    if isinstance(node, str) and ("://" in node):
        return [], [node]
    return [], []


def _select_tile_channel(resolution: dict) -> dict:
    endpoint = next(item for item in resolution["endpoints"] if "grpcTile" in item)
    delivery = endpoint["grpcTile"]
    parsed = urlsplit(delivery["targetUri"])
    return {
        "host": parsed.hostname,
        "port": parsed.port,
        "authority": delivery["authority"],
        "profile": delivery["transportProfile"],
        "tls": delivery["tlsRequired"],
        "service": delivery["serviceName"],
        "scene": delivery["sceneId"],
        "get_tile": (delivery["getTile"]["fullMethodName"], delivery["getTile"]["callShape"]),
        "stream_tiles": (
            delivery["streamTiles"]["fullMethodName"],
            delivery["streamTiles"]["callShape"],
        ),
    }


class SceneContractTests(unittest.TestCase):
    def test_list_and_get_cover_required_axes_and_explicit_unclassified(self) -> None:
        listed = _load_golden("scene_list_scenes_response.json")["scenes"]
        axes = {(s["sceneId"], s["servingFormat"], s["contentKind"]) for s in listed}
        self.assertIn(
            ("downtown-buildings", "SCENE_SERVING_FORMAT_THREE_D_TILES", "SCENE_CONTENT_KIND_BUILDING"),
            axes,
        )
        self.assertIn(
            ("harbor-point-cloud", "SCENE_SERVING_FORMAT_THREE_D_TILES", "SCENE_CONTENT_KIND_POINT_CLOUD"),
            axes,
        )
        self.assertIn(
            ("legacy-district", "SCENE_SERVING_FORMAT_THREE_D_TILES", "SCENE_CONTENT_KIND_UNCLASSIFIED"),
            axes,
        )
        unclassified = _load_golden("scene_get_scene_unclassified_response.json")["scene"]
        self.assertEqual("SCENE_CONTENT_KIND_UNCLASSIFIED", unclassified["contentKind"])

    def test_endpoint_format_enum_is_closed_and_covered_by_goldens(self) -> None:
        members = _enum_members("SceneEndpointFormat")
        self.assertEqual(
            [
                "SCENE_ENDPOINT_FORMAT_UNSPECIFIED",
                "SCENE_ENDPOINT_FORMAT_THREE_D_TILES",
                "SCENE_ENDPOINT_FORMAT_I3S",
                "SCENE_ENDPOINT_FORMAT_QUANTIZED_MESH",
                "SCENE_ENDPOINT_FORMAT_COPC",
            ],
            members,
        )
        covered: set[str] = set()
        for name in (
            "scene_resolve_public_http_response.json",
            "scene_resolve_copc_http_response.json",
            "scene_resolve_quantized_mesh_response.json",
        ):
            for endpoint in _load_golden(name)["endpoints"]:
                covered.add(endpoint["endpointFormat"])
        self.assertEqual(set(members[1:]), covered)

    def test_http_delivery_carries_post_access_session_only_when_protected(self) -> None:
        public = _load_golden("scene_resolve_public_http_response.json")
        for endpoint in public["endpoints"]:
            self.assertIn("http", endpoint)
            self.assertNotIn("accessSession", endpoint["http"])

        for name in (
            "scene_resolve_protected_http_response.json",
            "scene_resolve_copc_http_response.json",
        ):
            endpoint = _load_golden(name)["endpoints"][0]
            self.assertTrue(endpoint["auth"]["requiresAuthentication"])
            session = endpoint["http"]["accessSession"]
            self.assertTrue(session["href"].startswith("https://"))
            self.assertEqual("POST", session["method"])

    def test_grpc_delivery_selects_native_and_web_channels_without_http_session(self) -> None:
        native = _load_golden("scene_resolve_grpc_native_response.json")
        web = _load_golden("scene_resolve_grpc_web_response.json")
        for payload in (native, web):
            endpoint = payload["endpoints"][0]
            self.assertNotIn("http", endpoint)
            self.assertNotIn("accessSession", endpoint["grpcTile"])

        native_channel = _select_tile_channel(native)
        web_channel = _select_tile_channel(web)
        self.assertEqual(
            {
                "host": "grpc.maps.example.test",
                "port": 443,
                "authority": "grpc.maps.example.test:443",
                "profile": "SCENE_GRPC_TRANSPORT_PROFILE_GRPC",
                "tls": True,
                "service": "geospatial.v1.TileService",
                "scene": "protected-campus",
                "get_tile": ("geospatial.v1.TileService/GetTile", "SCENE_GRPC_CALL_SHAPE_UNARY"),
                "stream_tiles": (
                    "geospatial.v1.TileService/StreamTiles",
                    "SCENE_GRPC_CALL_SHAPE_SERVER_STREAMING",
                ),
            },
            native_channel,
        )
        self.assertEqual("web.maps.example.test", web_channel["host"])
        self.assertEqual(8443, web_channel["port"])
        self.assertEqual("SCENE_GRPC_TRANSPORT_PROFILE_GRPC_WEB", web_channel["profile"])
        self.assertEqual("downtown-buildings", web_channel["scene"])

    def test_scene_goldens_carry_no_credentials_or_user_info_uris(self) -> None:
        for name in SCENE_GOLDENS:
            keys, uris = _collect_keys_and_uris(_load_golden(name))
            self.assertEqual(set(), FORBIDDEN_CREDENTIAL_KEYS & set(keys), name)
            for uri in uris:
                parsed = urlsplit(uri)
                self.assertIsNone(parsed.username, uri)
                self.assertIsNone(parsed.password, uri)
                self.assertEqual("", parsed.query, uri)


if __name__ == "__main__":
    unittest.main()
