"""Notion data-source and nested block reads. Never follow external content links."""

import json
import re
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from .redact import mask, mask_block
from .sync import Page


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _option(prop):
    """The first chosen option of a select or multi-select property."""
    value = prop.get("select") if "select" in prop else (prop.get("multi_select") or [None])[0]
    return (value or {}).get("name")


def _moment(prop):
    """A date property's start, or the time an automatic created/edited-time property holds."""
    if "date" in prop:
        return (prop.get("date") or {}).get("start")
    return prop.get("created_time") or prop.get("last_edited_time")


_HEADINGS = {"heading_1": 1, "heading_2": 2, "heading_3": 3}
# Sections of the team's templates (project logging, meeting notes, final blog post), recognised
# from the outermost heading. Other headings keep the page free-form.
_SECTIONS = (("TL;DR", "TL;DR"), ("BRIEF", "BRIEF"), ("결정 사항", "결정 사항"), ("결정사항", "결정 사항"),
             ("회의 안건", "회의 안건"), ("작업 요약", "작업 요약"), ("진행 상황", "진행 상황"),
             ("활동 진행과정", "활동 진행과정"), ("활동회고", "활동회고"), ("초기 기획서", "초기 기획서"))
_NUMBERING = re.compile(r"^(?:[0-9X]+\s*[.)]\s*|#\s*)")
# Writing instructions the templates ship with. A callout that starts with one of these is guidance
# from that block on; a line marked to be deleted, or a template sentence, is guidance on its own.
_GUIDANCE_CALLOUTS = ("[작성 안내사항]", "최종제출 전 안내사항")
_GUIDANCE_LINE_MARK = "이 줄은 지우고 작성해주세요"
_GUIDANCE_LINES = frozenset({
    "어떤 내용에 관한 기록인지 간단하게 작성해주세요!", "참고자료 링크를 추가해주시면 됩니다!",
    "어떤 활동을 했는지 기록해주세요. 자세하게 작성할 수록 좋지만, 굳이 자세할 필요는 없답니다! ;)",
    "이런식으로", "목록형으로만", "남겨주세요 ;)", "한_문장으로_간략하게_예정내용_기입",
    "회의 전 안건도 미리 기입해두면 좋아요!", "링크는_여기에_붙여넣기",
})


def _section(headings):
    """The template section of the outermost heading, if it is one the templates use."""
    if not headings:
        return None
    # "4. 결정 사항 & 다음 작업" is the decisions section; "의사결정 트리 사용법" is not.
    title = _NUMBERING.sub("", headings[0][1]).strip()
    return next((name for mark, name in _SECTIONS if title.startswith(mark)), None)


class Notion:
    def __init__(self, token, source_id, project, chunk_type, audience=("aolda-members",),
                 project_property="프로젝트명", recorded_property="기록일자"):
        # project=None selects every page of the data source, whatever its project or status.
        # audience names the reader groups allowed to see this source's pages.
        # Each data source names the properties that group its pages and date them differently.
        if not token:
            raise ValueError("A Notion token is required")
        if project == "":
            raise ValueError("The project name must not be empty")
        self.token = token
        self.source_id = str(UUID(source_id))
        self.project = project
        self.chunk_type = chunk_type
        if not audience or not all(audience):
            raise ValueError("At least one audience group is required")
        self.audience = tuple(sorted(set(audience)))
        self.project_property = project_property
        self.recorded_property = recorded_property
        self._opener = build_opener(_NoRedirect())

    def request(self, method, path, body=None):
        req = Request(
            "https://api.notion.com/v1/" + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": "Bearer " + self.token,
                "Notion-Version": "2025-09-03",
                "Content-Type": "application/json",
            },
        )
        for attempt in range(4):
            try:
                with self._opener.open(req, timeout=25) as response:
                    return json.load(response)
            except HTTPError as err:
                err.close()
                if attempt == 3 or err.code not in (429, 500, 502, 503, 504, 529):
                    raise
                delay = max(2**attempt, int(err.headers.get("Retry-After", "0")))
                if delay > 60:
                    raise
                sleep(delay)

    def check(self):
        schema = self.request("GET", "data_sources/" + self.source_id)["properties"]
        if self.project is None:
            return
        for key, kind, name in (
            ("Status", "status", "Done"),
            ("프로젝트명", "select", self.project),
        ):
            prop = schema[key]
            if prop["type"] != kind or name not in {
                opt["name"] for opt in prop[kind]["options"]
            }:
                raise ValueError(
                    "Notion database schema does not match the configured project or status"
                )

    def _list(self, method, path, body):
        cursor = None
        visited = set()
        while True:
            params = {"page_size": 100, **body}
            if cursor is not None:
                params["start_cursor"] = cursor
            if method == "GET":
                data = self.request(method, path + "?" + urlencode(params))
            else:
                data = self.request(method, path, params)
            if data.get("request_status", {}).get("type") == "incomplete":
                raise ValueError("Incomplete Notion result set")
            yield from data["results"]
            if not data["has_more"]:
                return
            cursor = data["next_cursor"]
            if not cursor or cursor in visited:
                raise ValueError("Incomplete Notion pagination")
            visited.add(cursor)

    @staticmethod
    def _page(raw, project_property="프로젝트명", recorded_property="기록일자"):
        parent = raw["parent"]
        source_id = parent.get("data_source_id")
        props = raw["properties"]
        # If a page was moved to another parent, its properties may change entirely.
        status = props.get("Status", {}).get("status") or {}
        title = next((prop["title"] for prop in props.values() if prop.get("type") == "title"), [])
        return Page(
            str(UUID(raw["id"])),
            raw["last_edited_time"],
            _option(props.get(project_property, {})),
            status.get("name"),
            bool(raw.get("is_archived") or raw.get("archived") or raw.get("in_trash")),
            str(UUID(source_id)) if source_id else None,
            # Masked like the body: the title is shown on the map and in every citation.
            mask("".join(part["plain_text"] for part in title)),
            _moment(props.get(recorded_property, {})),
        )

    def _read(self, raw):
        return self._page(raw, self.project_property, self.recorded_property)

    def pages(self, since):
        if since is not None:
            body = {
                "filter": {
                    "timestamp": "last_edited_time",
                    "last_edited_time": {"on_or_after": since},
                }
            }
        elif self.project is None:
            body = {}
        else:
            body = {
                "filter": {
                    "and": [
                        {"property": "프로젝트명", "select": {"equals": self.project}},
                        {"property": "Status", "status": {"equals": "Done"}},
                    ]
                }
            }
        for raw in self._list("POST", f"data_sources/{self.source_id}/query", body):
            yield self._read(raw)

    def page(self, page_id):
        try:
            return self._read(self.request("GET", "pages/" + str(UUID(page_id))))
        except HTTPError as err:
            if err.code == 404:
                return None
            raise

    def chunks(self, page_id):
        output = []
        # The headings above the current block, outermost first: (level, text).
        headings = []
        # Whether a private key opened in an earlier block has not been closed yet.
        key_open = [False]

        def visit(parent_id, guidance=False, in_callout=False):
            for block in self._list("GET", f"blocks/{parent_id}/children", {}):
                kind = block["type"]
                if (
                    block.get("is_archived")
                    or block.get("archived")
                    or block.get("in_trash")
                    or kind in ("child_page", "child_database", "synced_block")
                ):
                    continue
                block_id = str(UUID(block["id"]))
                value = block[kind]
                if kind == "table_row":
                    text = "\t".join(
                        "".join(item["plain_text"] for item in cell)
                        for cell in value["cells"]
                    )
                elif kind == "equation":
                    text = value["expression"]
                else:
                    text = "".join(
                        item["plain_text"]
                        for item in value.get("rich_text", value.get("caption", []))
                    )
                # Before splitting, so no value is cut in two at an excerpt edge, and before the heading
                # path and revision are taken from it: nothing stored or embedded holds the value.
                text, key_open[0] = mask_block(text, key_open[0])
                level = _HEADINGS.get(kind)
                if level:
                    # A heading closes the headings at its level and below.
                    headings[:] = [item for item in headings if item[0] < level]
                stripped = " ".join(text.split())
                marked = any(mark in stripped for mark in _GUIDANCE_CALLOUTS)
                if in_callout and marked and kind != "callout":
                    guidance = True  # this block and the rest of the callout it heads
                # A callout that says it is guidance is so with everything inside it, not its siblings.
                here = (guidance or (kind == "callout" and marked) or stripped in _GUIDANCE_LINES
                        or _GUIDANCE_LINE_MARK in stripped)
                place = {"heading": " › ".join(item[1] for item in headings)[:300], "section": _section(headings),
                         "guidance": here}
                url = f"https://www.notion.so/{UUID(page_id).hex}#{UUID(block_id).hex}"
                for start in range(0, len(text), 1000):
                    excerpt = text[start : start + 1000]
                    if excerpt.strip():
                        output.append(
                            self.chunk_type(
                                block_id=block_id, start=start, text=excerpt, url=url,
                                order=len(output), **place,
                            )
                        )
                if level and stripped:
                    headings.append((level, stripped[:100]))
                if block["has_children"]:
                    # Headings inside a callout or column end with it; a toggle heading's own text stays.
                    outer = list(headings)
                    visit(block_id, here, kind == "callout")
                    headings[:] = outer

        visit(str(UUID(page_id)))
        return output
