#!/usr/bin/env python3
"""title_editor.py — chuẩn hóa TIÊU ĐỀ clip cho AutoClip V2.7 (việc T05 trong kế hoạch 90 ngày).

Vì sao có file này: `scripts/shorts_pro.py` và `scripts/cut_clips.py` thuộc **core đã khoá**
(core.lock.json) — sửa vào là `verify_core.py` báo "Core file mismatch" và engine từ chối chạy.
Hàm `editorial_title()` của core chỉ *cắt đôi câu thoại* cho vừa 2 dòng, nên clip ra có tiêu đề
kiểu "thì cái quan trọng nhất là chúng ta phải hiểu rằng" — đúng lỗi T05 mô tả.

Cách sửa đúng (không đụng core): bản kế hoạch clip do người biên tập viết phải mang sẵn
`title` (câu tiêu đề thật) + `title_lines` (1–2 dòng, mỗi dòng ≤64 ký tự). File này là công cụ
soạn và kiểm tra dạng tiêu đề đó. Core vẫn nhận `title_lines` từ plan nên không cần sửa core.

Dùng:
  python3 scripts/title_editor.py --text "thì cái quan trọng nhất là chúng ta phải hiểu rằng cái bảng điều hành nó là cửa duy nhất"
  python3 scripts/title_editor.py --kiem "Bảng điều hành là cửa duy nhất để anh nhìn ra mọi việc"
  python3 scripts/title_editor.py --text "..." --youtube      # in luôn tiêu đề YouTube (≤200 ký tự)
"""
import argparse
import re
import sys
import unicodedata

MAX_LINE = 64          # core cut_clips.py chỉ nhận title_lines ≤ 64 ký tự
MAX_TITLE = 200        # giới hạn tiêu đề YouTube

# Từ đệm nói miệng ở ĐẦU câu — tiêu đề không được bắt đầu bằng mấy chữ này.
DAU_THUA = re.compile(
    r"^(?:thì|và|mà|nhưng|rồi|còn|vậy|nên|cho nên|bởi vì|do đó|kiểu như|kiểu là|kiểu|"
    r"à|ờ|ừm|ừ|thế|đấy|đó|hả|chứ|nha|nhé|vâng|dạ)+[\s,.:;-]*", re.I)
# Từ đệm nói miệng ở CUỐI câu.
CUOI_THUA = re.compile(
    r"[\s,.:;-]*(?:vậy đó nha|vậy đó|vậy á|đó nha|đó ạ|đó|đấy|ấy|nha|nhé|nghe|á|ạ|hả|chứ|"
    r"vậy|thì|mà|luôn|hết|ạ)+[\s,.!?]*$", re.I)

# Chỗ được phép ngắt dòng (ngắt trước liên từ phụ, không ngắt giữa cụm danh từ).
NGAT = (" nghĩa là ", " tức là ", " có nghĩa là ", " đó là ", " mà ", " thì ", " nên ",
        " nhưng ", " vì ", " để ", " khi ", " nếu ", " còn ", " và ", " với ", ":",
        " là ", ", ")

# đầu dòng nối tiếp còn sót liên từ nói miệng → bỏ để dòng tiêu đề đọc ra hồn
DAU_NOI = re.compile(r"^(?:thì|mà|và|nên|nhưng|vì|rồi|còn|cho nên|vậy|đó là|thế là)[\s,]*", re.I)


def lam_sach(text):
    """Bỏ khoảng trắng thừa, ký tự rác ASR, từ đệm đầu/cuối. Chạy lặp tới khi ổn định."""
    t = unicodedata.normalize("NFC", (text or "").strip())
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([,.:;!?])", r"\1", t)
    t = t.strip('"“”\'‘’|-–— ')
    t = re.sub(r"\b(nếu|khi|vì|lúc|để)\s+mà\b", r"\1", t, flags=re.I)
    truoc = None
    while truoc != t:
        truoc = t
        t = DAU_THUA.sub("", t).strip()
        t = CUOI_THUA.sub("", t).strip()
        t = re.sub(r"[,\s]+$", "", t)
    if not t:
        return ""
    # viết hoa chữ đầu, giữ nguyên các từ viết hoa sẵn (AI, Hermes, MCP…)
    return t[0].upper() + t[1:]


def cat_dong(t, max_line=MAX_LINE, max_lines=2):
    """Cắt thành ≤ max_lines dòng, mỗi dòng ≤ max_line ký tự, ngắt ở ranh giới cụm từ."""
    if len(t) <= max_line:
        return (t,)
    # chọn điểm ngắt gần giữa nhất mà cả hai bên đều vừa 1 dòng
    diem = [i for i, sep in ((t.find(s), s) for s in NGAT) if i > 0]
    diem = [i for i in diem if i <= max_line and len(t) - i <= max_line + 1]
    if diem:
        i = min(diem, key=lambda i: abs(i - len(t) / 2))
        a, b = t[:i].strip(" ,"), t[i:].strip(" ,")
        if a and b:
            return _dep_dong((a, b)) if max_lines == 2 else (_dep_dong((a,))[0],)
    # không có ranh giới đẹp → GIỮ CÂU ĐẦU trọn nghĩa (bỏ đuôi), không bẻ giữa cụm từ
    giu = [i for i, sep in ((t.find(s), s) for s in NGAT) if 0 < i <= max_line]
    if giu:
        return (_dep_dong((t[:max(giu)].strip(" ,"),))[0],)
    i = t.rfind(" ", 0, max_line + 1)
    return (_dep_dong((t[:i].strip() if i > 0 else t[:max_line],))[0],)


def _dep_dong(dong):
    """Dọn từng dòng: bỏ liên từ nối còn sót, viết hoa đầu dòng."""
    out = []
    for d in dong:
        d = DAU_NOI.sub("", d.strip()).strip(" ,")
        d = CUOI_THUA.sub("", d).strip(" ,")
        if d:
            out.append(d[0].upper() + d[1:])
    return tuple(out)


def tieu_de(text, max_lines=2):
    """Trả về tuple các dòng tiêu đề đã sạch (dùng trực tiếp cho trường title_lines)."""
    s = lam_sach(text)
    if not s:
        return ()
    dong = cat_dong(s, max_lines=max_lines)
    return tuple(d for d in dong if d)


def co_van_de(dong):
    """Trả về danh sách lỗi dạng tiêu đề (rỗng = đạt)."""
    loi = []
    if not dong:
        return ["tiêu đề rỗng"]
    if len(dong) > 2:
        loi.append(f"quá 2 dòng ({len(dong)} dòng)")
    for k, d in enumerate(dong):
        if len(d) > MAX_LINE:
            loi.append(f"dòng dài {len(d)} ký tự (> {MAX_LINE}): {d[:40]}…")
        if k == 0 and not d[:1].isupper():
            loi.append(f"chưa viết hoa đầu dòng: {d[:40]}")
        if DAU_THUA.match(d):
            loi.append(f"bắt đầu bằng từ đệm: {d[:40]}")
        if CUOI_THUA.search(d):
            loi.append(f"kết thúc bằng từ đệm: {d[:40]}")
    if re.search(r"\b(và|mà|nên|nhưng|vì|để|khi|nếu|với|rằng|là|của|cho|nó|đó|này|kia|ấy|"
                 r"rồi|thì|đây|những|các|một)$", dong[-1], re.I):
        loi.append(f"dòng cuối bị cắt giữa cụm từ: …{dong[-1][-30:]}")
    return loi


def main():
    ap = argparse.ArgumentParser(description="Soạn/kiểm tiêu đề clip cho AutoClip V2.7")
    ap.add_argument("--text", help="câu gốc cần làm tiêu đề")
    ap.add_argument("--kiem", help="kiểm một tiêu đề đã có (thoát mã 1 nếu chưa đạt)")
    ap.add_argument("--youtube", action="store_true", help="in thêm tiêu đề YouTube (≤200 ký tự)")
    ap.add_argument("--dong", type=int, default=2, choices=(1, 2))
    a = ap.parse_args()

    if a.kiem is not None:
        dong = tuple(x.strip() for x in re.split(r"\s*\|\s*|\n", a.kiem) if x.strip())
        loi = co_van_de(dong)
        if loi:
            print("CHƯA ĐẠT:")
            for x in loi:
                print("  -", x)
            return 1
        print("ĐẠT:", " | ".join(dong))
        return 0

    if not a.text:
        ap.error("cần --text hoặc --kiem")

    truoc = a.text.strip()
    dong = tieu_de(a.text, max_lines=a.dong)
    if not dong:
        print("! không tạo được tiêu đề từ câu này")
        return 1
    print("câu gốc :", truoc[:100])
    print("title_lines:", list(dong))
    print("JSON     :", '{"title_lines": ' + str(list(dong)).replace("'", '"') + "}")
    for d in dong:
        print(f"   [{len(d):>2} ký tự] {d}")
    loi = co_van_de(dong)
    print("kiểm dạng:", "ĐẠT" if not loi else "CHƯA ĐẠT — " + "; ".join(loi))
    if a.youtube:
        td = " — ".join(dong)[:MAX_TITLE]
        print("tiêu đề YouTube:", td)
    return 0


if __name__ == "__main__":
    sys.exit(main())
