"""Reuse the upstream ZhongYu protocol, but never scan the root as a task inbox."""
import hashlib
import json
import uuid
from typing import NamedTuple, Optional
from urllib.parse import urlsplit

import zy_client
import zy_upload


REPLY_PREFIXES = ("AI回复", "【电脑】")


class PageSnapshot(NamedTuple):
    urls: list
    stamp: Optional[str]
    has_inserted_image: bool = False


def is_question(note):
    return (str(note.get("type")) != "0" and bool(note.get("fileId"))
            and not note.get("isRecycleBin") and not note.get("shared") and not note.get("wasDeleted") and not note.get("isDeleted")
            and not str(note.get("fileName") or "").startswith(REPLY_PREFIXES))


def active_folders(items, parent):
    return [n for n in items
            if str(n.get("type")) == "0" and str(n.get("parentId", parent)) == parent
            and str(n.get("fileId") or "").strip() not in ("", "0", parent)
            and not any(n.get(k) for k in ("isRecycleBin", "isDeleted", "wasDeleted", "shared"))]


class Channel:
    def __init__(self, credentials):
        self.cli = zy_client.build_client(credentials)

    def children(self, parent):
        query = self.cli.enc(f"parentid={parent}&isNoteNode=true")
        text = self.cli._authed_get(self.cli.api_base + "/CloudNotes/api/Notes/GetByParentId?" + query)
        value = json.loads(self.cli.dec(json.loads(text)["data"]))
        notes = value.get("noteList")
        if not isinstance(notes, list) or any(not isinstance(n, dict) for n in notes):
            raise ValueError("invalid_note_list")
        return notes

    def resolve(self, config):
        folder = config["control_dir"].strip()
        if folder == "0":
            raise ValueError("不允许使用根目录作为提问文件夹")
        parent = config["work_dir"]
        # A tablet can delete and recreate a folder without changing its name.
        folders = active_folders(self.children(parent), parent)
        if folder and any(str(n["fileId"]) == folder for n in folders):
            return folder
        name = config["control_subdir"].strip()
        found = [n for n in folders if str(n.get("fileName", "")).strip() == name]
        if len(found) > 1:
            raise ValueError("存在重名文件夹，请明确配置 control_dir")
        if found:
            folder = str(found[0]["fileId"])
        elif config["create_folder"]:
            folder = str(zy_upload.create_folder(self.cli, name, parent) or "").strip()
        else:
            raise ValueError("提问文件夹不存在；不会退回根目录")
        if not folder or folder in ("0", parent):
            raise ValueError("无效的提问文件夹")
        return folder

    def rename_folder(self, parent, folder, original, title):
        items = self.children(parent)
        row = next((n for n in active_folders(items, parent) if str(n["fileId"]) == folder), None)
        if not row or row.get("fileName") != original:
            return row.get('fileName') if row else None  # Retain a manual rename.
        payload = dict(parentId=parent, fileId=folder, fileName=original, type="0",
                       fileUrl=row.get("fileUrl") or "")
        zy_upload._check_index(items, payload)
        taken = {n.get("fileName") for n in items if n is not row}
        candidate, i = title, 1
        while candidate in taken:
            i += 1
            candidate = f"{title} ({i})"
        payload["fileName"] = candidate
        zy_upload._write_index(self.cli, payload)
        zy_upload._check_index(self.children(parent), payload)
        return candidate

    def rename_question(self, folder, note, title):
        payload = dict(fileId=note["fileId"], parentId=folder, type="12",
                       fileUrl=note.get("fileUrl") or "", fileName=note["fileName"])
        zy_upload._check_index([note], payload)
        payload["fileName"] = title
        zy_upload._write_index(self.cli,payload)
        return zy_upload._check_index(self.children(folder),payload)

    def page_snapshot(self, note_id, limit):
        resources = self.cli.get_resources(note_id)
        content = sorted(tuple(str(row.get(k) or "") for k in
                               ("id","pageIndex","resourceType","md5","ossImageUrl"))
                         for row in resources if not row.get("wasDeleted"))
        stamp = hashlib.sha256(json.dumps(content).encode()).hexdigest() if content else None
        urls, inserted = self._select_images(resources, limit)
        return PageSnapshot(urls, stamp, inserted)

    def images(self, note_id, limit):
        return self.resource_images(self.cli.get_resources(note_id),limit)

    @staticmethod
    def resource_images(resources, limit):
        return Channel._select_images(resources, limit)[0]

    @staticmethod
    def _select_images(resources, limit):
        found = []
        image_pages = set()
        for resource in resources:
            if resource.get("wasDeleted"):
                continue
            url = str(resource.get("ossImageUrl") or "").strip()
            parts = urlsplit(url)
            if (parts.scheme not in ("http", "https") or not parts.hostname
                    or parts.username or parts.password or len(url) > 8192):
                continue
            name = parts.path.rsplit("/", 1)[-1].lower()
            if not name.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
                continue
            preview = name == "screenshot.png" or str(resource.get("resourceType")) == "2"
            if preview and str(resource.get("md5")).upper() in (
                    "3F5CEDB9706E1A6FC2999EEC5E116252", "538BC7AC54289E9EAA758C50A006AE59"):
                continue
            page = int(resource.get("pageIndex") or 0)
            if str(resource.get("resourceType")) == "0":
                image_pages.add(page)
            found.append((page, not preview, url))
        previews = {page for page, attachment, _ in found if not attachment}
        # The model sees the composite preview instead of the attachment on that page.
        selected = {}
        for page, attachment, url in sorted(found):
            if not attachment or page not in previews:
                selected.setdefault(url, page)
        urls = list(selected)[:limit]
        return urls, any(selected[url] in image_pages for url in urls)

    def upload(self, paths, name, folder, created, *, delivery_key=None):
        file_id = uuid.uuid5(uuid.NAMESPACE_URL, f"zhongyu-ai:{folder}:{delivery_key or name}").hex
        paths = paths if isinstance(paths, (list, tuple)) else [paths]
        return zy_upload.upload_note_page(self.cli, paths[0], name, parent_id=folder,
                                          progress=lambda *_: None, keep_source=True,
                                          file_id=file_id, page_time=created, editable_pages=paths)
