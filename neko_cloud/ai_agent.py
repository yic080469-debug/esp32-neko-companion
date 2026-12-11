"""Neko Cloud AI Agent Engine — OpenAI-compatible tool-calling agent for PPT, Code, Docs & Hub."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import resource
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx
from docx import Document
from docx.shared import Pt
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt as PptPt

logger = logging.getLogger("neko_cloud.ai")

CN_TZ = timezone(timedelta(hours=8))

DEFAULT_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_MODEL = "deepseek-ai/DeepSeek-V3.2"

PRESET_MODELS = [
    {"id": "deepseek-ai/DeepSeek-V3.2", "label": "DeepSeek-V3.2 (推荐 · 综合最强)"},
    {"id": "deepseek-ai/DeepSeek-V4-Flash", "label": "DeepSeek-V4-Flash (极速响应)"},
    {"id": "deepseek-ai/DeepSeek-V4-Pro", "label": "DeepSeek-V4-Pro (复杂代码/长文)"},
    {"id": "deepseek-ai/DeepSeek-R1", "label": "DeepSeek-R1 (深度思考)"},
    {"id": "deepseek-ai/DeepSeek-V3", "label": "DeepSeek-V3 (经典稳定)"},
]

PPT_THEMES: dict[str, dict[str, tuple[int, int, int]]] = {
    "dark_tech": {
        "bg": (15, 23, 42),
        "card": (30, 41, 59),
        "accent": (56, 189, 248),
        "accent2": (244, 114, 182),
        "title": (248, 250, 252),
        "body": (203, 213, 225),
        "muted": (148, 163, 184),
    },
    "clean_blue": {
        "bg": (248, 250, 252),
        "card": (255, 255, 255),
        "accent": (37, 99, 235),
        "accent2": (14, 165, 233),
        "title": (15, 23, 42),
        "body": (51, 65, 85),
        "muted": (100, 116, 139),
    },
    "warm_minimal": {
        "bg": (252, 250, 246),
        "card": (255, 255, 255),
        "accent": (217, 119, 6),
        "accent2": (180, 83, 9),
        "title": (28, 25, 23),
        "body": (68, 64, 60),
        "muted": (120, 113, 108),
    },
    "neko_pink": {
        "bg": (20, 18, 30),
        "card": (35, 31, 52),
        "accent": (255, 126, 182),
        "accent2": (88, 196, 221),
        "title": (252, 244, 250),
        "body": (218, 212, 232),
        "muted": (156, 148, 178),
    },
}

SYSTEM_PROMPT = """你是运行在主人阿里云私有服务器上的「星瞳 AI 工作助手」，擅长**真正交付可下载的成品文件**，包括制作精美的 PPT（.pptx）、编写并测试运行程序（Python / HTML / JS 等）、生成 Word（.docx）和 Excel（.xlsx）文档。

工作准则：
1. **以交付成品为目标**：
   - 用户让你做 PPT 时，直接调用 `create_ppt` 工具生成完整的 `.pptx` 文件（内容充实、结构清晰、每页 3~5 条精炼要点，善用 `bullets` / `two_col` / `cards` / `section` 等多样化版式，避免干瘪的空壳）。
   - 用户让你写程序/网页/工具时，直接用 `write_file` 写出完整可运行的代码文件；若是 Python 脚本，尽量用 `run_python` 实测跑通验证无报错；若是多文件项目，最后调用 `package_zip` 打包方便下载；若是网页应用/小游戏，写成自包含单文件 `.html` 方便用户直接点「在线预览」。
   - 用户让你写报告/方案/表格时，直接调用 `create_docx` 或 `create_excel` 生成真实文件。
2. **输出简洁明了**：生成文件后，在回复中简要总结你做了什么、包含哪些亮点，提醒用户点击下方文件卡片即可下载或在线预览。
3. **默认使用中文**回复和编写文档内容（代码标识符除外）。
4. 若用户的指令涉及记账/待办查询或添加待办，可调用 `neko_hub_action` 工具联动家中备用机中枢。
"""

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "create_ppt",
            "description": "生成一份排版精美的 16:9 宽屏 PowerPoint (.pptx) 文件并返回下载路径。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "文件名，必须以 .pptx 结尾，例如 report.pptx"},
                    "title": {"type": "string", "description": "封面主标题"},
                    "subtitle": {"type": "string", "description": "封面副标题或汇报人/日期信息"},
                    "theme": {
                        "type": "string",
                        "enum": ["dark_tech", "clean_blue", "warm_minimal", "neko_pink"],
                        "description": "视觉主题：dark_tech(深蓝科技)、clean_blue(清爽商务蓝)、warm_minimal(暖白极简)、neko_pink(暗夜粉青)",
                    },
                    "slides": {
                        "type": "array",
                        "description": "内容页数组（不含封面，封面会自动生成）",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "description": "本页标题"},
                                "layout": {
                                    "type": "string",
                                    "enum": ["bullets", "two_col", "cards", "section"],
                                    "description": "页面版式：bullets(要点列表)、two_col(左右对比两栏)、cards(2~4张信息卡片)、section(章节过渡页)",
                                },
                                "bullets": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "layout=bullets 时的要点列表（3~6条）",
                                },
                                "left_title": {"type": "string", "description": "layout=two_col 时左栏标题"},
                                "left_bullets": {"type": "array", "items": {"type": "string"}},
                                "right_title": {"type": "string", "description": "layout=two_col 时右栏标题"},
                                "right_bullets": {"type": "array", "items": {"type": "string"}},
                                "cards": {
                                    "type": "array",
                                    "description": "layout=cards 时的卡片数组（2~4张）",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "heading": {"type": "string"},
                                            "body": {"type": "string"},
                                        },
                                        "required": ["heading", "body"],
                                    },
                                },
                                "subtitle": {"type": "string", "description": "layout=section 时的副标题"},
                                "note": {"type": "string", "description": "可选演讲者备注"},
                            },
                            "required": ["title", "layout"],
                        },
                    },
                },
                "required": ["filename", "title", "slides"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_docx",
            "description": "生成排版规范的 Word (.docx) 文档。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "文件名，以 .docx 结尾"},
                    "title": {"type": "string", "description": "文档主标题"},
                    "subtitle": {"type": "string", "description": "可选副标题"},
                    "sections": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "heading": {"type": "string"},
                                "paragraphs": {"type": "array", "items": {"type": "string"}},
                                "bullets": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["heading"],
                        },
                    },
                },
                "required": ["filename", "title", "sections"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_excel",
            "description": "生成带样式表头与自适应列宽的 Excel (.xlsx) 表格文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "文件名，以 .xlsx 结尾"},
                    "sheets": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "description": "工作表名称"},
                                "headers": {"type": "array", "items": {"type": "string"}},
                                "rows": {
                                    "type": "array",
                                    "items": {"type": "array", "items": {"type": "string"}},
                                },
                            },
                            "required": ["name", "headers", "rows"],
                        },
                    },
                },
                "required": ["filename", "sheets"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "在当前会话工作区写入代码、网页(.html)或文本文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对路径，如 app.py、game.html、src/utils.py"},
                    "content": {"type": "string", "description": "完整文件内容"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取当前会话工作区中的文本文件内容。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "工作区内的相对路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列出当前会话工作区中的所有文件及大小。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_python",
            "description": "在隔离沙盒工作区中运行 Python 文件或代码片段以测试程序（限时 15 秒，无外部环境变量）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "要运行的工作区内 .py 文件相对路径（与 code 二选一）"},
                    "code": {"type": "string", "description": "直接执行的 Python 代码片段（与 file 二选一）"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "package_zip",
            "description": "将当前会话工作区中的多个项目文件打包成一个 .zip 压缩包方便一键下载。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "压缩包文件名，以 .zip 结尾"},
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选，指定要打包的相对路径列表；留空则打包当前工作区全部非 zip 文件",
                    },
                },
                "required": ["filename"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "neko_hub_action",
            "description": "读取主人云端镜像中的待办/记账/简报，或向家中备用机新增待办。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["get_summary", "add_todo"],
                        "description": "get_summary 获取简报/记账/待办摘要；add_todo 新增一条今日待办",
                    },
                    "content": {"type": "string", "description": "action=add_todo 时的待办内容"},
                },
                "required": ["action"],
            },
        },
    },
]


TOOL_REQUIRED_PERM: dict[str, str] = {
    "create_ppt": "ai_ppt",
    "create_docx": "ai_ppt",
    "create_excel": "ai_ppt",
    "write_file": "ai_code",
    "read_file": "ai_code",
    "list_files": "ai_code",
    "package_zip": "ai_code",
    "run_python": "ai_run_python",
    "neko_hub_action": "ai_hub_tool",
}


def _now_str() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _rgb(t: tuple[int, int, int]) -> RGBColor:
    return RGBColor(t[0], t[1], t[2])


def _set_bg(slide: Any, color: tuple[int, int, int]) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = _rgb(color)


def _style_run(run: Any, size_pt: int, color: tuple[int, int, int], bold: bool = False) -> None:
    run.font.size = PptPt(size_pt)
    run.font.color.rgb = _rgb(color)
    run.font.bold = bold
    run.font.name = "Microsoft YaHei"


def _add_rect(slide: Any, left: float, top: float, width: float, height: float, color: tuple[int, int, int]) -> Any:
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height)
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(color)
    shape.line.fill.background()
    try:
        shape.adjustments[0] = 0.06
    except Exception:
        pass
    return shape


def _add_textbox(
    slide: Any,
    left: float,
    top: float,
    width: float,
    height: float,
    text: str,
    size_pt: int,
    color: tuple[int, int, int],
    bold: bool = False,
    align: Any = PP_ALIGN.LEFT,
) -> Any:
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = PptPt(4)
    p = tf.paragraphs[0]
    p.alignment = align
    r = p.add_run()
    r.text = str(text or "")
    _style_run(r, size_pt, color, bold=bold)
    return tb


def _add_bullets(
    slide: Any,
    left: float,
    top: float,
    width: float,
    height: float,
    items: list[str],
    size_pt: int,
    color: tuple[int, int, int],
    accent: tuple[int, int, int],
) -> None:
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = tb.text_frame
    tf.word_wrap = True
    for idx, raw in enumerate(items or []):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.space_after = PptPt(12)
        p.line_spacing = 1.25
        dot = p.add_run()
        dot.text = "▸ "
        _style_run(dot, size_pt, accent, bold=True)
        txt = p.add_run()
        txt.text = str(raw)
        _style_run(txt, size_pt, color, bold=False)


def _render_pptx(target: Path, args: dict[str, Any]) -> int:
    theme_name = args.get("theme") or "dark_tech"
    pal = PPT_THEMES.get(theme_name, PPT_THEMES["dark_tech"])
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    # Cover slide
    cover = prs.slides.add_slide(blank)
    _set_bg(cover, pal["bg"])
    bar = cover.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(2.05), Inches(0.14), Inches(2.9))
    bar.fill.solid()
    bar.fill.fore_color.rgb = _rgb(pal["accent"])
    bar.line.fill.background()

    dec = cover.shapes.add_shape(MSO_SHAPE.OVAL, Inches(10.6), Inches(-1.0), Inches(4.2), Inches(4.2))
    dec.fill.solid()
    dec.fill.fore_color.rgb = _rgb(pal["card"])
    dec.line.fill.background()

    _add_textbox(cover, 1.25, 2.05, 10.6, 1.8, args.get("title", "演示文稿"), 42, pal["title"], bold=True)
    sub = args.get("subtitle") or f"由 Neko Cloud AI 生成 · {datetime.now(CN_TZ).strftime('%Y-%m-%d')}"
    _add_textbox(cover, 1.25, 4.05, 10.2, 1.0, sub, 20, pal["muted"], bold=False)

    slides_data = args.get("slides") or []
    total_pages = len(slides_data) + 1

    for idx, sdata in enumerate(slides_data, start=2):
        slide = prs.slides.add_slide(blank)
        _set_bg(slide, pal["bg"])
        layout = sdata.get("layout") or "bullets"
        title = sdata.get("title") or f"第 {idx} 页"

        if layout == "section":
            accent_line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(1.1), Inches(2.9), Inches(1.4), Inches(0.1))
            accent_line.fill.solid()
            accent_line.fill.fore_color.rgb = _rgb(pal["accent"])
            accent_line.line.fill.background()
            _add_textbox(slide, 1.1, 3.15, 11.1, 1.4, title, 40, pal["title"], bold=True)
            if sdata.get("subtitle"):
                _add_textbox(slide, 1.1, 4.65, 10.5, 0.9, sdata["subtitle"], 20, pal["muted"])
        else:
            # Header bar
            accent_pill = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.75), Inches(0.55), Inches(0.12), Inches(0.58))
            accent_pill.fill.solid()
            accent_pill.fill.fore_color.rgb = _rgb(pal["accent"])
            accent_pill.line.fill.background()
            _add_textbox(slide, 1.0, 0.48, 11.4, 0.75, title, 28, pal["title"], bold=True)

            if layout == "two_col":
                _add_rect(slide, 0.75, 1.5, 5.7, 5.25, pal["card"])
                _add_rect(slide, 6.85, 1.5, 5.7, 5.25, pal["card"])
                _add_textbox(slide, 1.05, 1.75, 5.1, 0.6, sdata.get("left_title") or "要点一", 20, pal["accent"], bold=True)
                _add_bullets(slide, 1.05, 2.45, 5.1, 4.0, sdata.get("left_bullets") or [], 16, pal["body"], pal["accent"])
                _add_textbox(slide, 7.15, 1.75, 5.1, 0.6, sdata.get("right_title") or "要点二", 20, pal["accent2"], bold=True)
                _add_bullets(slide, 7.15, 2.45, 5.1, 4.0, sdata.get("right_bullets") or [], 16, pal["body"], pal["accent2"])

            elif layout == "cards" and sdata.get("cards"):
                cards = list(sdata.get("cards") or [])[:4]
                n = max(1, len(cards))
                gap = 0.35
                total_w = 11.83
                card_w = (total_w - gap * (n - 1)) / n
                for ci, card in enumerate(cards):
                    x = 0.75 + ci * (card_w + gap)
                    _add_rect(slide, x, 1.6, card_w, 5.05, pal["card"])
                    top_strip = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(1.6), Inches(card_w), Inches(0.1))
                    top_strip.fill.solid()
                    top_strip.fill.fore_color.rgb = _rgb(pal["accent"] if ci % 2 == 0 else pal["accent2"])
                    top_strip.line.fill.background()
                    _add_textbox(slide, x + 0.25, 1.9, card_w - 0.5, 0.8, card.get("heading", ""), 20, pal["title"], bold=True)
                    _add_textbox(slide, x + 0.25, 2.8, card_w - 0.5, 3.6, card.get("body", ""), 15, pal["body"])
            else:
                _add_rect(slide, 0.75, 1.5, 11.83, 5.25, pal["card"])
                bullets = sdata.get("bullets") or []
                if not bullets and sdata.get("cards"):
                    bullets = [f"{c.get('heading','')}: {c.get('body','')}" for c in sdata["cards"]]
                _add_bullets(slide, 1.15, 1.85, 11.0, 4.6, bullets, 19, pal["body"], pal["accent"])

        # Footer page number
        _add_textbox(slide, 11.4, 6.95, 1.2, 0.35, f"{idx} / {total_pages}", 11, pal["muted"], align=PP_ALIGN.RIGHT)
        if sdata.get("note"):
            try:
                slide.notes_slide.notes_text_frame.text = str(sdata["note"])
            except Exception:
                pass

    prs.save(str(target))
    return total_pages


def _render_docx(target: Path, args: dict[str, Any]) -> None:
    doc = Document()
    title_p = doc.add_heading(str(args.get("title", "文档")), level=0)
    if args.get("subtitle"):
        p = doc.add_paragraph(str(args["subtitle"]))
        for r in p.runs:
            r.font.size = Pt(11)
    for sec in args.get("sections") or []:
        doc.add_heading(str(sec.get("heading", "")), level=1)
        for para in sec.get("paragraphs") or []:
            doc.add_paragraph(str(para))
        for b in sec.get("bullets") or []:
            doc.add_paragraph(str(b), style="List Bullet")
    doc.save(str(target))


def _render_excel(target: Path, args: dict[str, Any]) -> None:
    wb = Workbook()
    first = True
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    for sh in args.get("sheets") or []:
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = str(sh.get("name") or "Sheet1")[:31]
        headers = [str(h) for h in (sh.get("headers") or [])]
        if headers:
            ws.append(headers)
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
        for row in sh.get("rows") or []:
            ws.append([str(x) for x in row])
        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=8)
            ws.column_dimensions[col[0].column_letter].width = min(48, max(12, max_len * 1.4 + 4))
    wb.save(str(target))


class AIAgentManager:
    def __init__(
        self,
        conn: sqlite3.Connection,
        db_lock: threading.Lock,
        data_dir: Path,
        mirror_getter: Callable[[], tuple[dict[str, Any], dict[str, Any]]],
        hub_writer: Callable[..., Any],
    ) -> None:
        self.conn = conn
        self.db_lock = db_lock
        self.workspace_root = data_dir / "ai_workspace"
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.mirror_getter = mirror_getter
        self.hub_writer = hub_writer
        self._jobs: dict[str, dict[str, Any]] = {}
        self._init_tables()

    def _init_tables(self) -> None:
        with self.db_lock:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_sessions (
                    id TEXT PRIMARY KEY,
                    owner_id INTEGER NOT NULL DEFAULT 1,
                    title TEXT NOT NULL,
                    model TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(ai_sessions)").fetchall()}
            if "owner_id" not in cols:
                self.conn.execute("ALTER TABLE ai_sessions ADD COLUMN owner_id INTEGER NOT NULL DEFAULT 1")
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    artifacts TEXT NOT NULL DEFAULT '[]',
                    steps TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                )
                """
            )
            self.conn.commit()

    def get_config(self) -> dict[str, str]:
        with self.db_lock:
            rows = dict(self.conn.execute("SELECT key, value FROM ai_settings").fetchall())
        base_url = (rows.get("base_url") or os.environ.get("AI_BASE_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
        api_key = (rows.get("api_key") or os.environ.get("AI_API_KEY") or "").strip()
        model = (rows.get("model") or os.environ.get("AI_MODEL") or DEFAULT_MODEL).strip()
        return {"base_url": base_url, "api_key": api_key, "model": model}

    def get_public_config(self) -> dict[str, Any]:
        cfg = self.get_config()
        k = cfg["api_key"]
        masked = f"{k[:6]}...{k[-4:]}" if len(k) > 12 else ("已配置" if k else "")
        return {
            "base_url": cfg["base_url"],
            "model": cfg["model"],
            "api_key_configured": bool(k),
            "api_key_masked": masked,
            "preset_models": PRESET_MODELS,
        }

    def update_config(self, base_url: str | None, api_key: str | None, model: str | None) -> dict[str, Any]:
        updates: dict[str, str] = {}
        if base_url is not None and base_url.strip():
            updates["base_url"] = base_url.strip().rstrip("/")
        if api_key is not None and api_key.strip():
            updates["api_key"] = api_key.strip()
        if model is not None and model.strip():
            updates["model"] = model.strip()
        if updates:
            with self.db_lock:
                for k, v in updates.items():
                    self.conn.execute(
                        "INSERT INTO ai_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (k, v),
                    )
                self.conn.commit()
        return self.get_public_config()

    def _safe_session_id(self, sid: str) -> str:
        clean = "".join(ch for ch in (sid or "") if ch.isalnum() or ch in "-_")
        if not clean or len(clean) > 48:
            raise ValueError("invalid session id")
        return clean

    def _session_dir(self, sid: str) -> Path:
        safe = self._safe_session_id(sid)
        d = (self.workspace_root / safe).resolve()
        if self.workspace_root.resolve() not in d.parents:
            raise ValueError("invalid session directory")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def resolve_workspace_file(self, sid: str, rel_path: str) -> Path:
        root = self._session_dir(sid)
        clean = (rel_path or "").replace("\\", "/").lstrip("/")
        if not clean or ".." in Path(clean).parts:
            raise ValueError("invalid file path")
        target = (root / clean).resolve()
        if root != target and root not in target.parents:
            raise ValueError("path escapes workspace")
        return target

    def list_workspace_files(self, sid: str) -> list[dict[str, Any]]:
        root = self._session_dir(sid)
        items: list[dict[str, Any]] = []
        for p in sorted(root.rglob("*"), key=lambda x: x.stat().st_mtime if x.is_file() else 0, reverse=True):
            if p.is_file() and not p.name.startswith("."):
                rel = p.relative_to(root).as_posix()
                ext = p.suffix.lower()
                items.append(
                    {
                        "path": rel,
                        "name": p.name,
                        "size": p.stat().st_size,
                        "ext": ext,
                        "previewable": ext in {".html", ".htm", ".svg", ".png", ".jpg", ".jpeg", ".md", ".txt", ".py", ".js", ".css", ".json"},
                        "url": f"/api/ai/files/{sid}/{rel}",
                    }
                )
        return items

    def list_sessions(self, owner_id: int) -> list[dict[str, Any]]:
        with self.db_lock:
            rows = self.conn.execute(
                "SELECT id, title, model, created_at, updated_at FROM ai_sessions WHERE owner_id=? ORDER BY updated_at DESC LIMIT 30",
                (owner_id,),
            ).fetchall()
        return [
            {"id": r[0], "title": r[1], "model": r[2], "created_at": r[3], "updated_at": r[4]}
            for r in rows
        ]

    def create_session(self, owner_id: int, title: str = "新对话", model: str | None = None) -> dict[str, Any]:
        sid = uuid.uuid4().hex[:12]
        now = _now_str()
        mdl = (model or self.get_config()["model"]).strip()
        with self.db_lock:
            self.conn.execute(
                "INSERT INTO ai_sessions (id, owner_id, title, model, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (sid, owner_id, title[:60], mdl, now, now),
            )
            self.conn.commit()
        self._session_dir(sid)
        return {"id": sid, "owner_id": owner_id, "title": title[:60], "model": mdl, "created_at": now, "updated_at": now}

    def is_session_owner(self, sid: str, owner_id: int) -> bool:
        safe = self._safe_session_id(sid)
        with self.db_lock:
            row = self.conn.execute("SELECT owner_id FROM ai_sessions WHERE id=?", (safe,)).fetchone()
        return bool(row and int(row[0]) == int(owner_id))

    def get_session_detail(self, sid: str, owner_id: int) -> dict[str, Any] | None:
        safe = self._safe_session_id(sid)
        with self.db_lock:
            srow = self.conn.execute(
                "SELECT id, title, model, created_at, updated_at FROM ai_sessions WHERE id=? AND owner_id=?",
                (safe, owner_id),
            ).fetchone()
            if not srow:
                return None
            mrows = self.conn.execute(
                "SELECT id, role, content, artifacts, steps, created_at FROM ai_messages WHERE session_id=? ORDER BY id ASC",
                (safe,),
            ).fetchall()
        messages = []
        for r in mrows:
            messages.append(
                {
                    "id": r[0],
                    "role": r[1],
                    "content": r[2],
                    "artifacts": json.loads(r[3] or "[]"),
                    "steps": json.loads(r[4] or "[]"),
                    "created_at": r[5],
                }
            )
        return {
            "session": {"id": srow[0], "title": srow[1], "model": srow[2], "created_at": srow[3], "updated_at": srow[4]},
            "messages": messages,
            "files": self.list_workspace_files(safe),
        }

    def delete_session(self, sid: str, owner_id: int) -> bool:
        safe = self._safe_session_id(sid)
        with self.db_lock:
            row = self.conn.execute("SELECT id FROM ai_sessions WHERE id=? AND owner_id=?", (safe, owner_id)).fetchone()
            if not row:
                return False
            self.conn.execute("DELETE FROM ai_messages WHERE session_id=?", (safe,))
            cur = self.conn.execute("DELETE FROM ai_sessions WHERE id=? AND owner_id=?", (safe, owner_id))
            self.conn.commit()
        wdir = self.workspace_root / safe
        if wdir.is_dir():
            shutil.rmtree(wdir, ignore_errors=True)
        return cur.rowcount > 0

    def delete_user_sessions(self, owner_id: int) -> None:
        with self.db_lock:
            sids = [r[0] for r in self.conn.execute("SELECT id FROM ai_sessions WHERE owner_id=?", (owner_id,)).fetchall()]
            for sid in sids:
                self.conn.execute("DELETE FROM ai_messages WHERE session_id=?", (sid,))
            self.conn.execute("DELETE FROM ai_sessions WHERE owner_id=?", (owner_id,))
            self.conn.commit()
        for sid in sids:
            wdir = self.workspace_root / sid
            if wdir.is_dir():
                shutil.rmtree(wdir, ignore_errors=True)

    def _add_message(self, sid: str, role: str, content: str, artifacts: list[dict] | None = None, steps: list[str] | None = None) -> None:
        now = _now_str()
        with self.db_lock:
            self.conn.execute(
                "INSERT INTO ai_messages (session_id, role, content, artifacts, steps, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    sid,
                    role,
                    content,
                    json.dumps(artifacts or [], ensure_ascii=False),
                    json.dumps(steps or [], ensure_ascii=False),
                    now,
                ),
            )
            self.conn.execute("UPDATE ai_sessions SET updated_at=? WHERE id=?", (now, sid))
            self.conn.commit()

    def _update_title_if_default(self, sid: str, user_text: str) -> None:
        short = user_text.strip().replace("\n", " ")[:24]
        if not short:
            return
        with self.db_lock:
            row = self.conn.execute("SELECT title FROM ai_sessions WHERE id=?", (sid,)).fetchone()
            if row and row[0] in {"新对话", ""}:
                self.conn.execute("UPDATE ai_sessions SET title=? WHERE id=?", (short, sid))
                self.conn.commit()

    def _run_sandbox_python(self, sid: str, args: dict[str, Any]) -> dict[str, Any]:
        root = self._session_dir(sid)
        file_arg = (args.get("file") or "").strip()
        code_arg = args.get("code") or ""
        if file_arg:
            target = self.resolve_workspace_file(sid, file_arg)
            if not target.is_file():
                return {"ok": False, "error": f"文件不存在: {file_arg}"}
            cmd = [sys.executable, str(target)]
        elif code_arg.strip():
            cmd = [sys.executable, "-c", code_arg]
        else:
            return {"ok": False, "error": "请提供 file 或 code 参数"}

        safe_env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/tmp",
            "LANG": "C.UTF-8",
            "PYTHONIOENCODING": "utf-8",
        }

        def _preexec() -> None:
            try:
                resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
                resource.setrlimit(resource.RLIMIT_CPU, (12, 12))
            except Exception:
                pass

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(root),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=15.0,
                preexec_fn=_preexec,
            )
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "")[:3500],
                "stderr": (proc.stderr or "")[:2000],
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "执行超时（限制 15 秒）"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def _execute_tool(
        self, sid: str, name: str, raw_args: str, produced: list[dict[str, Any]], allowed_perms: set[str]
    ) -> dict[str, Any]:
        req_perm = TOOL_REQUIRED_PERM.get(name)
        if req_perm and req_perm not in allowed_perms:
            return {"ok": False, "error": f"当前账号未获授权使用工具 {name}（缺少权限 {req_perm}）"}
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else {}
        except Exception as exc:
            return {"ok": False, "error": f"JSON 参数解析失败: {exc}"}

        try:
            if name == "create_ppt":
                fn = str(args.get("filename") or "presentation.pptx").strip()
                if not fn.lower().endswith(".pptx"):
                    fn += ".pptx"
                target = self.resolve_workspace_file(sid, os.path.basename(fn))
                pages = await asyncio.to_thread(_render_pptx, target, args)
                art = {"name": target.name, "path": target.name, "size": target.stat().st_size, "url": f"/api/ai/files/{sid}/{target.name}", "previewable": False}
                produced.append(art)
                return {"ok": True, "file": target.name, "pages": pages, "size_bytes": art["size"], "download_url": art["url"]}

            if name == "create_docx":
                fn = str(args.get("filename") or "document.docx").strip()
                if not fn.lower().endswith(".docx"):
                    fn += ".docx"
                target = self.resolve_workspace_file(sid, os.path.basename(fn))
                await asyncio.to_thread(_render_docx, target, args)
                art = {"name": target.name, "path": target.name, "size": target.stat().st_size, "url": f"/api/ai/files/{sid}/{target.name}", "previewable": False}
                produced.append(art)
                return {"ok": True, "file": target.name, "size_bytes": art["size"], "download_url": art["url"]}

            if name == "create_excel":
                fn = str(args.get("filename") or "sheet.xlsx").strip()
                if not fn.lower().endswith(".xlsx"):
                    fn += ".xlsx"
                target = self.resolve_workspace_file(sid, os.path.basename(fn))
                await asyncio.to_thread(_render_excel, target, args)
                art = {"name": target.name, "path": target.name, "size": target.stat().st_size, "url": f"/api/ai/files/{sid}/{target.name}", "previewable": False}
                produced.append(art)
                return {"ok": True, "file": target.name, "size_bytes": art["size"], "download_url": art["url"]}

            if name == "write_file":
                rel = str(args.get("path") or "").strip()
                content = str(args.get("content") or "")
                target = self.resolve_workspace_file(sid, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                rel_norm = target.relative_to(self._session_dir(sid)).as_posix()
                ext = target.suffix.lower()
                art = {
                    "name": target.name,
                    "path": rel_norm,
                    "size": target.stat().st_size,
                    "url": f"/api/ai/files/{sid}/{rel_norm}",
                    "previewable": ext in {".html", ".htm", ".svg", ".md", ".txt", ".py", ".js", ".css", ".json"},
                }
                produced.append(art)
                return {"ok": True, "path": rel_norm, "size_bytes": art["size"], "url": art["url"]}

            if name == "read_file":
                target = self.resolve_workspace_file(sid, str(args.get("path") or ""))
                if not target.is_file():
                    return {"ok": False, "error": "文件不存在"}
                txt = target.read_text(encoding="utf-8", errors="ignore")
                return {"ok": True, "content": txt[:12000], "truncated": len(txt) > 12000}

            if name == "list_files":
                return {"ok": True, "files": self.list_workspace_files(sid)}

            if name == "run_python":
                return await asyncio.to_thread(self._run_sandbox_python, sid, args)

            if name == "package_zip":
                fn = str(args.get("filename") or "project.zip").strip()
                if not fn.lower().endswith(".zip"):
                    fn += ".zip"
                root = self._session_dir(sid)
                target = self.resolve_workspace_file(sid, os.path.basename(fn))
                req_paths = args.get("paths") or []
                files_to_zip: list[Path] = []
                if req_paths:
                    for rp in req_paths:
                        p = self.resolve_workspace_file(sid, str(rp))
                        if p.is_file() and p != target:
                            files_to_zip.append(p)
                else:
                    for p in root.rglob("*"):
                        if p.is_file() and p != target and not p.name.endswith(".zip"):
                            files_to_zip.append(p)
                with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
                    for p in files_to_zip:
                        zf.write(p, p.relative_to(root).as_posix())
                art = {"name": target.name, "path": target.name, "size": target.stat().st_size, "url": f"/api/ai/files/{sid}/{target.name}", "previewable": False}
                produced.append(art)
                return {"ok": True, "file": target.name, "files_packed": len(files_to_zip), "size_bytes": art["size"], "download_url": art["url"]}

            if name == "neko_hub_action":
                act = args.get("action")
                if act == "get_summary":
                    mirror, meta = self.mirror_getter()
                    return {
                        "ok": True,
                        "last_sync_at": meta.get("last_sync_at"),
                        "brief": (mirror.get("morning_brief") or {}).get("brief"),
                        "ledger_today": (mirror.get("ledger_today") or {}).get("summary"),
                        "ledger_month": (mirror.get("ledger_month") or {}).get("summary"),
                        "todos": ((mirror.get("todos") or {}).get("items") or [])[:15],
                    }
                if act == "add_todo":
                    content = str(args.get("content") or "").strip()
                    if not content:
                        return {"ok": False, "error": "待办内容不能为空"}
                    res = await self.hub_writer("POST", "/api/todos", {"content": content, "is_today": True})
                    return {"ok": True, "result": res}
                return {"ok": False, "error": f"不支持的 action: {act}"}

            return {"ok": False, "error": f"未知工具: {name}"}
        except Exception as exc:
            logger.exception("tool %s error", name)
            return {"ok": False, "error": str(exc)}

    def start_chat_job(
        self,
        sid: str,
        owner_id: int,
        user_text: str,
        allowed_perms: set[str],
        model_override: str | None = None,
    ) -> dict[str, Any]:
        safe_sid = self._safe_session_id(sid)
        if not self.is_session_owner(safe_sid, owner_id):
            raise ValueError("无权访问该会话")
        cfg = self.get_config()
        if not cfg["api_key"]:
            raise ValueError("尚未配置 AI API Key，请联系管理员配置")

        model = (model_override or cfg["model"] or DEFAULT_MODEL).strip()
        self._update_title_if_default(safe_sid, user_text)
        self._add_message(safe_sid, "user", user_text)

        job_id = uuid.uuid4().hex[:12]
        job: dict[str, Any] = {
            "id": job_id,
            "owner_id": owner_id,
            "session_id": safe_sid,
            "status": "running",
            "steps": [f"🧠 正在调用 {model.split('/')[-1]} 思考..."],
            "reply": "",
            "artifacts": [],
            "error": "",
            "created_at": time.time(),
        }
        self._jobs[job_id] = job
        if len(self._jobs) > 40:
            oldest = sorted(self._jobs.items(), key=lambda kv: kv[1]["created_at"])[:-30]
            for old_id, _ in oldest:
                self._jobs.pop(old_id, None)

        asyncio.create_task(self._run_job(job, safe_sid, owner_id, cfg["base_url"], cfg["api_key"], model, set(allowed_perms)))
        return {"job_id": job_id, "session_id": safe_sid, "status": "running"}

    def get_job(self, job_id: str, owner_id: int) -> dict[str, Any] | None:
        job = self._jobs.get(job_id)
        if not job or int(job.get("owner_id", -1)) != int(owner_id):
            return None
        return job

    async def _run_job(
        self,
        job: dict[str, Any],
        sid: str,
        owner_id: int,
        base_url: str,
        api_key: str,
        model: str,
        allowed_perms: set[str],
    ) -> None:
        try:
            detail = self.get_session_detail(sid, owner_id)
            history = (detail or {}).get("messages") or []
            allowed_tools = [
                td for td in TOOL_DEFINITIONS
                if TOOL_REQUIRED_PERM.get(td["function"]["name"], "") in allowed_perms
            ]
            sys_prompt = SYSTEM_PROMPT
            if not allowed_tools:
                sys_prompt += "\n当前用户仅开通了纯文本对话权限，无法生成/执行文件工具，请直接用文字高质量回答。"

            llm_messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
            for m in history[-14:]:
                if m["role"] in {"user", "assistant"}:
                    content = m["content"]
                    if m["role"] == "assistant" and m.get("artifacts"):
                        fnames = ", ".join(a.get("path", "") for a in m["artifacts"])
                        content += f"\n[已生成文件: {fnames}]"
                    llm_messages.append({"role": m["role"], "content": content})

            produced: list[dict[str, Any]] = []
            final_text = ""
            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

            async with httpx.AsyncClient(timeout=120.0) as client:
                for step_idx in range(8):
                    payload: dict[str, Any] = {
                        "model": model,
                        "messages": llm_messages,
                        "temperature": 0.4,
                        "max_tokens": 4096,
                    }
                    if allowed_tools:
                        payload["tools"] = allowed_tools
                    r = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
                    if r.status_code != 200:
                        err_txt = r.text[:300]
                        raise RuntimeError(f"模型 API 返回 HTTP {r.status_code}: {err_txt}")
                    body = r.json()
                    msg = body["choices"][0]["message"]
                    tool_calls = msg.get("tool_calls") or []
                    assistant_content = msg.get("content") or ""

                    if not tool_calls:
                        final_text = assistant_content.strip() or "已完成任务。"
                        break

                    llm_messages.append(
                        {
                            "role": "assistant",
                            "content": assistant_content,
                            "tool_calls": tool_calls,
                        }
                    )

                    for tc in tool_calls:
                        fn_name = tc["function"]["name"]
                        fn_args = tc["function"].get("arguments", "{}")
                        step_label = f"🔧 执行工具: {fn_name}"
                        try:
                            parsed_preview = json.loads(fn_args)
                            target_hint = parsed_preview.get("filename") or parsed_preview.get("path") or parsed_preview.get("file") or ""
                            if target_hint:
                                step_label = f"🔧 {fn_name} → {target_hint}"
                        except Exception:
                            pass
                        job["steps"].append(step_label)
                        result = await self._execute_tool(sid, fn_name, fn_args, produced, allowed_perms)
                        llm_messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": json.dumps(result, ensure_ascii=False),
                            }
                        )
                    job["steps"].append("🧠 整理结果中...")
                else:
                    final_text = "已完成多步工具调用，请查看下方生成的文件。"

            dedup: dict[str, dict[str, Any]] = {}
            for a in produced:
                dedup[a["path"]] = a
            final_arts = list(dedup.values())

            self._add_message(sid, "assistant", final_text, artifacts=final_arts, steps=job["steps"])
            job["reply"] = final_text
            job["artifacts"] = final_arts
            job["status"] = "done"
        except Exception as exc:
            logger.exception("AI job %s failed", job["id"])
            job["error"] = str(exc)
            job["status"] = "error"
            self._add_message(sid, "assistant", f"⚠️ 执行出错：{exc}", steps=job["steps"])
