"""학교축제 방문자 사전등록 앱 (Streamlit + 구글시트/Apps Script)"""
import io
import re

import qrcode
import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageFont

PURPOSES = ["축제 관람", "학생·교직원 가족", "학교 관계자", "초청 및 업무", "공연", "기타"]
ID_PATTERN = re.compile(r"^F-[A-Z2-9]{8}$")


def setting(name, default=""):
    try:
        return st.secrets.get(name, default)
    except FileNotFoundError:  # secrets 파일이 아직 없는 경우
        return default


FESTIVAL_NAME = setting("FESTIVAL_NAME", "학교축제")
RETENTION = setting("RETENTION", "축제 종료 후 30일 이내 파기")
API_URL = setting("APPS_SCRIPT_URL")
API_KEY = setting("API_KEY")


# ---------------------------------------------------------------- 구글시트 연동
class ApiError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류"""


def call_api(action, **payload):
    try:
        res = requests.post(
            API_URL, json={"key": API_KEY, "action": action, **payload}, timeout=40
        )
        res.raise_for_status()
        data = res.json()
    except (requests.RequestException, ValueError) as exc:
        print(f"[구글시트 연결 오류] {type(exc).__name__}")
        raise ApiError(
            "구글시트에 연결하지 못했습니다. 잠시 후 같은 내용으로 다시 눌러 주세요. "
            "이미 저장되었더라도 중복 등록되지 않습니다."
        ) from exc
    if not data.get("ok") and data.get("code") != "not_found":
        print(f"[구글시트 응답 오류] {data.get('code')}")
        raise ApiError(data.get("message", "처리 중 오류가 발생했습니다."))
    return data


# ---------------------------------------------------------------- QR코드
def qr_text(card):
    """QR에 담는 내용. 연락처와 학번은 유출을 막기 위해 넣지 않는다."""
    return (
        f"[{FESTIVAL_NAME} 방문자]\n"
        f"등록번호: {card['id']}\n"
        f"학교: {card['school']}\n"
        f"이름: {card['name']}\n"
        f"방문목적: {card['purpose']}\n"
        f"상태: {card['status']}"
    )


@st.cache_data(show_spinner=False, max_entries=500)
def make_qr_png(text, reg_id):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=12, border=4)
    qr.add_data(text)
    qr.make(fit=True)
    code = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    # QR 아래에 등록번호를 적어, 스캔이 안 될 때도 확인할 수 있게 한다.
    canvas = Image.new("RGB", (code.width, code.height + 56), "white")
    canvas.paste(code, (0, 0))
    ImageDraw.Draw(canvas).text(
        (code.width / 2, code.height + 8), reg_id, fill="black",
        font=ImageFont.load_default(size=40), anchor="mm",
    )
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- 기기(브라우저) 보관함
# 등록번호만 브라우저에 저장하고, 다시 열면 구글시트에서 확인해 QR을 보여 준다.
device_store = st.components.v2.component(
    "festival_device_store",
    js="""
    const KEY = "festival_visitor_id";
    let last;
    export default function ({ data, setStateValue }) {
      let value = "NONE";
      try {
        if (data.action === "save") localStorage.setItem(KEY, data.value);
        if (data.action === "clear") localStorage.removeItem(KEY);
        value = localStorage.getItem(KEY) || "NONE";
      } catch (e) { /* 저장이 막힌 브라우저 */ }
      if (value !== last) { last = value; setStateValue("stored", value); }
    }
    """,
)


def keep(card, notice=None):
    st.session_state.card = card
    st.session_state.store = {"action": "save", "value": card["id"]}
    st.session_state.notice = notice


def forget():
    if st.session_state.card:
        st.session_state.ignored = st.session_state.card["id"]
    st.session_state.card = None
    st.session_state.store = {"action": "clear", "value": ""}
    st.session_state.notice = None


def restore_from_device():
    """이 기기에 보관된 QR이 있으면 불러온다."""
    result = device_store(
        key="device_store", data=st.session_state.store, on_stored_change=lambda: None
    )
    stored = result.stored
    if (
        st.session_state.card
        or not stored
        or not ID_PATTERN.match(stored)
        or stored == st.session_state.ignored
    ):
        return
    try:
        with st.spinner("보관된 QR코드를 불러오는 중입니다..."):
            data = call_api("get", id=stored)
    except ApiError:
        st.warning("보관된 QR코드가 있지만 지금은 불러올 수 없습니다.")
        st.button("다시 불러오기")
        st.stop()
    if data["ok"]:
        keep(data["card"])
    else:  # 관리자가 시트에서 삭제한 등록
        st.session_state.ignored = stored
        forget()
    st.rerun()


# ---------------------------------------------------------------- 입력 검사
def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def plain(text):
    """마크다운 기호를 글자 그대로 보이게 한다."""
    return re.sub(r"([\\`*_{}\[\]()<>#+\-.!|~$:&])", r"\\\1", text)


def normalize_phone(text):
    digits = re.sub(r"\D", "", text or "")
    if digits.startswith("82"):
        digits = "0" + digits[2:].lstrip("0")
    return digits if re.fullmatch(r"01[016789]\d{7,8}", digits) else None


# ---------------------------------------------------------------- 화면
def show_card():
    card = st.session_state.card
    if st.session_state.notice:
        st.info(st.session_state.notice)
    with st.container(border=True):
        st.subheader(f"✅ {plain(card['name'])}님, {plain(card['status'])}")
        png = make_qr_png(qr_text(card), card["id"])
        _, middle, _ = st.columns([1, 4, 1])
        middle.image(png, width="stretch")
        # 입력값이 서식으로 해석되지 않도록 st.text 사용
        st.text(f"학교: {card['school']}\n방문 목적: {card['purpose']}\n등록일시: {card['created']}")
    st.download_button(
        "QR코드 이미지로 저장", png, file_name=f"festival_qr_{card['id']}.png",
        mime="image/png", type="primary", width="stretch", on_click="ignore",
    )
    st.caption(
        "이 QR코드는 이 기기에 보관되어, 같은 브라우저로 앱을 다시 열면 바로 보입니다. "
        "카카오톡 안에서 열어 저장이 안 되면 QR을 길게 눌러 저장하거나 화면을 캡처해 주세요."
    )
    with st.expander("이 기기에서 다른 사람을 등록하려면"):
        st.write(
            "먼저 위 QR을 이미지로 저장한 뒤 이 기기에서 지워 주세요. 등록은 취소되지 않으며, "
            "‘내 QR 찾기’에서 이름과 연락처로 다시 볼 수 있습니다."
        )
        st.button("이 기기에서 QR 지우기", on_click=forget)


def show_register():
    with st.form("register", border=False):
        school = st.text_input("학교 *", max_chars=40, placeholder="예: 한빛고등학교 (없으면 ‘해당 없음’)")
        student_no = st.text_input("학번", max_chars=20, placeholder="학생만 입력 (예: 20315)")
        name = st.text_input("이름 *", max_chars=30)
        phone = st.text_input("연락처 *", max_chars=20, placeholder="예: 010-1234-5678")
        purpose = st.selectbox("방문 목적 *", PURPOSES, index=None, placeholder="선택해 주세요")
        st.caption(
            f"개인정보 수집 안내 · 항목: 학교, 학번, 이름, 연락처, 방문 목적 · "
            f"목적: 축제 방문자 확인 · 보관: {RETENTION} · "
            "동의하지 않을 수 있으나, 이 경우 사전등록이 불가합니다. 만 14세 미만은 보호자가 동의해 주세요."
        )
        agree = st.checkbox("개인정보 수집·이용에 동의합니다. *")
        submitted = st.form_submit_button("등록완료", type="primary", width="stretch")
    if not submitted:
        return

    school, student_no, name = clean(school), clean(student_no), clean(name)
    phone_digits = normalize_phone(phone)
    problems = []
    if not school:
        problems.append("학교를 입력해 주세요.")
    if not name:
        problems.append("이름을 입력해 주세요.")
    if not phone_digits:
        problems.append("연락처를 휴대전화 번호 형식으로 입력해 주세요.")
    if not purpose:
        problems.append("방문 목적을 선택해 주세요.")
    if not agree:
        problems.append("개인정보 수집·이용에 동의해 주세요.")
    if problems:
        st.error("  \n".join(problems))
        return
    try:
        with st.spinner("등록하는 중입니다..."):
            data = call_api(
                "register", school=school, studentNo=student_no, name=name,
                phone=phone_digits, purpose=purpose,
            )
    except ApiError as exc:
        st.error(str(exc))
        return
    keep(data["card"], "이미 등록되어 있어 기존 QR코드를 보여 드립니다. (1인 1개)" if data["duplicate"] else None)
    st.rerun()


def show_find():
    st.write("등록할 때 입력한 이름과 연락처로 QR코드를 다시 볼 수 있습니다.")
    with st.form("find", border=False):
        name = st.text_input("이름", max_chars=30, key="find_name")
        phone = st.text_input("연락처", max_chars=20, key="find_phone")
        submitted = st.form_submit_button("내 QR 찾기", type="primary", width="stretch")
    if not submitted:
        return
    name, phone_digits = clean(name), normalize_phone(phone)
    if not name or not phone_digits:
        st.error("이름과 휴대전화 번호를 정확히 입력해 주세요.")
        return
    try:
        with st.spinner("찾는 중입니다..."):
            data = call_api("find", name=name, phone=phone_digits)
    except ApiError as exc:
        st.error(str(exc))
        return
    if not data["ok"]:
        st.error("일치하는 등록 정보가 없습니다.")
        return
    keep(data["card"])
    st.rerun()


def main():
    st.set_page_config(page_title=f"{FESTIVAL_NAME} 방문자 사전등록", page_icon="🎉")
    st.header(f"🎉 {FESTIVAL_NAME} 방문자 사전등록")
    if not API_URL or not API_KEY:
        st.warning("아직 구글시트가 연결되지 않았습니다. README의 3단계대로 Secrets를 입력해 주세요.")
        st.stop()

    st.session_state.setdefault("card", None)
    st.session_state.setdefault("store", {"action": "read", "value": ""})
    st.session_state.setdefault("ignored", None)
    st.session_state.setdefault("notice", None)

    restore_from_device()
    if st.session_state.card:
        show_card()
        return
    register_tab, find_tab = st.tabs(["사전 등록", "내 QR 찾기"])
    with register_tab:
        show_register()
    with find_tab:
        show_find()


main()
