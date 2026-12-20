"""Test cho công cụ chuẩn hóa tiêu đề clip (T05). Chạy: python3 -m pytest tests/ -q"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from title_editor import MAX_LINE, co_van_de, lam_sach, tieu_de  # noqa: E402

CAU_THOAI = [
    "thì cái quan trọng nhất là chúng ta phải hiểu rằng cái bảng điều hành nó là cửa duy nhất để anh",
    "và nếu mà anh không có hệ thống thì coi như là anh đang làm việc bằng trí nhớ của mình vậy đó nha",
    "Hermes Agent có một điểm rất mạnh mà hầu hết mọi người không biết đó là",
    "tôi quay video và nhờ AI đăng, cách thiết lập rất nhanh và đơn giản cho người mới bắt đầu luôn",
]


def test_khong_bat_dau_bang_tu_dem():
    for cau in CAU_THOAI:
        s = lam_sach(cau)
        assert s[0].isupper(), s
        for dem in ("Thì ", "Và ", "Mà ", "Nếu mà ", "Vậy đó"):
            assert not s.startswith(dem), s


def test_toi_da_hai_dong_va_do_dai_moi_dong():
    for cau in CAU_THOAI:
        dong = tieu_de(cau)
        assert 1 <= len(dong) <= 2, dong
        for d in dong:
            assert len(d) <= MAX_LINE, (d, len(d))


def test_khong_ket_thuc_bang_tu_dem():
    for cau in CAU_THOAI:
        dong = tieu_de(cau)
        for d in dong:
            for duoi in (" nha", " nhé", " vậy đó", " đó", " thì", " mà", " ạ"):
                assert not d.lower().endswith(duoi), d


def test_tach_dong_o_ranh_gioi_cum_tu():
    dong = tieu_de(CAU_THOAI[3])
    assert dong == ("Tôi quay video và nhờ AI đăng",
                    "Cách thiết lập rất nhanh và đơn giản cho người mới bắt đầu"), dong


def test_don_cap_tu_thua():
    assert lam_sach("và nếu mà anh không có hệ thống") == "Nếu anh không có hệ thống"


def test_kiem_dang_loi():
    assert co_van_de(["thì cái này là sai"]) != []
    assert co_van_de(["Đây là câu bị cắt giữa cụm từ là"]) != []
    assert co_van_de(["x" * (MAX_LINE + 1)]) != []


def test_kiem_dang_dat():
    assert co_van_de(["Bảng điều hành là cửa duy nhất",
                      "Không có hệ thống, anh chỉ làm việc bằng trí nhớ"]) == []


def test_cau_rat_dai_khong_vo_dong():
    dong = tieu_de(" ".join(["kiến thức"] * 60))
    assert len(dong) <= 2 and all(len(d) <= MAX_LINE for d in dong), dong
