"""OPC(Open Packaging Conventions) パッケージの最小実装。

PPTX を「パート名 -> バイト列」の辞書として扱い、リレーションシップと
Content Types を操作する。XML の中身には必要な箇所以外触れず、未対応要素を壊さない。
"""
from __future__ import annotations

import hashlib
import posixpath
import zipfile
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS_P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
NS = {"p": NS_P, "a": NS_A, "r": NS_R, "rel": NS_PKG_REL, "ct": NS_CT, "p14": NS_P14}

RT = NS_R + "/"  # リレーション種別の接頭辞 (…/relationships/slide 等)
CT_FILE = "[Content_Types].xml"


def qn(tag: str) -> str:
    """'p:sldId' -> '{ns}sldId'"""
    prefix, local = tag.split(":")
    return "{%s}%s" % (NS[prefix], local)


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def to_bytes(el: etree._Element) -> bytes:
    return etree.tostring(el, xml_declaration=True, encoding="UTF-8", standalone=True)


def rels_path(part: str) -> str:
    d, f = posixpath.split(part)
    return posixpath.join(d, "_rels", f + ".rels")


@dataclass
class Rel:
    id: str
    type: str
    target: str  # 内部なら絶対パート名(先頭スラッシュなし)、外部ならそのままのURL
    external: bool

    @property
    def kind(self) -> str:
        return self.type.rsplit("/", 1)[-1]


class Rels:
    """1パート分の .rels。読み書きは Package 経由で行う。"""

    def __init__(self, source: str, root: etree._Element | None):
        self.source = source  # 所有パート ("" はパッケージ直下)
        self.root = root if root is not None else etree.Element(qn("rel:Relationships"), nsmap={None: NS_PKG_REL})

    @property
    def base(self) -> str:
        return posixpath.dirname(self.source)

    def _to_rel(self, r: etree._Element) -> Rel:
        ext = r.get("TargetMode") == "External"
        tgt = r.get("Target")
        if not ext:
            if tgt.startswith("/"):
                tgt = tgt[1:]
            else:
                tgt = posixpath.normpath(posixpath.join(self.base, tgt))
        return Rel(r.get("Id"), r.get("Type"), tgt, ext)

    def __iter__(self):
        for r in self.root.findall("rel:Relationship", NS):
            yield self._to_rel(r)

    def get(self, rid: str) -> Rel | None:
        for r in self:
            if r.id == rid:
                return r
        return None

    def ids(self) -> set[str]:
        return {r.get("Id") for r in self.root.findall("rel:Relationship", NS)}

    def new_id(self) -> str:
        used = self.ids()
        n = 1
        while "rId%d" % n in used:
            n += 1
        return "rId%d" % n

    def add(self, type_: str, target: str, external: bool = False, rid: str | None = None) -> str:
        rid = rid or self.new_id()
        r = etree.SubElement(self.root, qn("rel:Relationship"))
        r.set("Id", rid)
        r.set("Type", type_)
        if external:
            r.set("Target", target)
            r.set("TargetMode", "External")
        else:
            r.set("Target", posixpath.relpath(target, self.base or "."))
        return rid

    def remove(self, rid: str) -> None:
        for r in self.root.findall("rel:Relationship", NS):
            if r.get("Id") == rid:
                self.root.remove(r)

    def retarget(self, rid: str, target: str) -> None:
        for r in self.root.findall("rel:Relationship", NS):
            if r.get("Id") == rid:
                r.set("Target", posixpath.relpath(target, self.base or "."))


class Package:
    def __init__(self, parts: dict[str, bytes], order: list[str]):
        self.parts = parts
        self.order = order  # 書き出し時の並び(元ファイルの順序を保つ)
        ct = etree.fromstring(parts[CT_FILE])
        self.ct_defaults = {d.get("Extension").lower(): d.get("ContentType") for d in ct.findall("ct:Default", NS)}
        self.ct_overrides = {o.get("PartName").lstrip("/"): o.get("ContentType") for o in ct.findall("ct:Override", NS)}

    # ------------------------------------------------------------------ I/O
    @classmethod
    def open(cls, path: str | Path) -> "Package":
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            return cls({n: z.read(n) for n in names}, names)

    @classmethod
    def from_bytes(cls, data: bytes) -> "Package":
        import io

        return cls.open(io.BytesIO(data))

    def save(self, path: str | Path) -> None:
        self._write_ct()
        names = [CT_FILE] + [n for n in self.order if n != CT_FILE and n in self.parts]
        names += sorted(n for n in self.parts if n not in set(names))
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for n in names:
                z.writestr(n, self.parts[n])

    def to_bytes(self) -> bytes:
        import io

        buf = io.BytesIO()
        self.save(buf)
        return buf.getvalue()

    def _write_ct(self) -> None:
        root = etree.Element(qn("ct:Types"), nsmap={None: NS_CT})
        for ext, ct in self.ct_defaults.items():
            d = etree.SubElement(root, qn("ct:Default"))
            d.set("Extension", ext)
            d.set("ContentType", ct)
        for name, ct in self.ct_overrides.items():
            if name in self.parts:
                o = etree.SubElement(root, qn("ct:Override"))
                o.set("PartName", "/" + name)
                o.set("ContentType", ct)
        self.parts[CT_FILE] = to_bytes(root)

    # ------------------------------------------------------------------ parts
    def xml(self, name: str) -> etree._Element:
        return etree.fromstring(self.parts[name])

    def set_xml(self, name: str, root: etree._Element) -> None:
        self.parts[name] = to_bytes(root)

    def content_type(self, name: str) -> str | None:
        if name in self.ct_overrides:
            return self.ct_overrides[name]
        base = posixpath.basename(name)
        return self.ct_defaults.get(base.rsplit(".", 1)[-1].lower()) if "." in base else None

    def add_part(self, name: str, data: bytes, content_type: str | None = None) -> None:
        self.parts[name] = data
        if content_type and self.content_type(name) != content_type:
            self.ct_overrides[name] = content_type

    def remove_part(self, name: str) -> None:
        self.parts.pop(name, None)
        self.parts.pop(rels_path(name), None)
        self.ct_overrides.pop(name, None)

    def unique_name(self, pattern: str) -> str:
        """'ppt/slides/slide%d.xml' のようなパターンから未使用の名前を返す。"""
        n = 1
        while pattern % n in self.parts:
            n += 1
        return pattern % n

    # ------------------------------------------------------------------ rels
    def rels(self, part: str) -> Rels:
        rp = "_rels/.rels" if part == "" else rels_path(part)
        return Rels(part, etree.fromstring(self.parts[rp]) if rp in self.parts else None)

    def set_rels(self, rels: Rels) -> None:
        rp = "_rels/.rels" if rels.source == "" else rels_path(rels.source)
        self.parts[rp] = to_bytes(rels.root)

    def prune(self) -> list[str]:
        """パッケージ直下から辿れないパートを削除し、削除した名前を返す。"""
        seen: set[str] = set()
        stack = [""]
        while stack:
            part = stack.pop()
            for r in self.rels(part):
                if not r.external and r.target in self.parts and r.target not in seen:
                    seen.add(r.target)
                    stack.append(r.target)
        keep = set(seen) | {CT_FILE, "_rels/.rels"} | {rels_path(p) for p in seen}
        removed = [n for n in self.parts if n not in keep]
        for n in removed:
            self.remove_part(n)
        return removed
