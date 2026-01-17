import json
import uuid
import random
from datetime import datetime, timedelta, timezone

import streamlit as st

from db import (
    init_db,
    get_db,
    seed_data,
    User,
    UserSession,
    CanteenSettings,
    MenuItem,
    MenuPlan,
    Order,
    LockerCell,
)

from auth import hash_password, verify_password

st.set_page_config(
    page_title="Умная столовая MVP",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# ---------------------------
# Константы
# ---------------------------

WEEKDAYS = [
    (0, "Понедельник"),
    (1, "Вторник"),
    (2, "Среда"),
    (3, "Четверг"),
    (4, "Пятница"),
]

SLOTS = [
    ("BREAKFAST", "Завтрак"),
    ("LUNCH", "Обед"),
    ("DINNER", "Ужин"),
]

CATEGORY_ORDER = [
    "Каши",
    "Супы",
    "Мясо",
    "Гарниры",
    "Салаты",
    "Выпечка",
    "Напитки",
    "Десерты",
    "Другое",
]

CATEGORY_ALIASES = {
    "каши": "Каши",
    "каша": "Каши",
    "супы": "Супы",
    "суп": "Супы",
    "мясо": "Мясо",
    "второе": "Мясо",
    "горячее": "Мясо",
    "гарнир": "Гарниры",
    "гарниры": "Гарниры",
    "салат": "Салаты",
    "салаты": "Салаты",
    "выпечка": "Выпечка",
    "булочки": "Выпечка",
    "хлеб": "Выпечка",
    "напитки": "Напитки",
    "напиток": "Напитки",
    "десерт": "Десерты",
    "десерты": "Десерты",
}
SHOW_DEV_LOGIN_HINTS = False

def canon_category(raw: str | None) -> str:
    s = (raw or "").strip().lower().replace("ё", "е")
    if not s:
        return "Другое"
    return CATEGORY_ALIASES.get(s, "Другое")


def key_slug(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum() or ch in "_-")


# ---------------------------
# Helpers: sid, sessions
# ---------------------------

def _get_sid_from_query() -> str | None:
    val = st.query_params.get("sid")
    if not val:
        return None
    if isinstance(val, list):
        return val[0] if val else None
    return str(val)


def ensure_sid() -> str:
    sid = _get_sid_from_query()
    if sid:
        return sid

    new_sid = uuid.uuid4().hex
    st.query_params["sid"] = new_sid

    # Важно: не делаем st.stop(), чтобы не было "белого экрана".
    return new_sid



def open_new_session_link():
    new_sid = uuid.uuid4().hex
    st.markdown(
        f"""
        <a href="?sid={new_sid}" target="_blank"
           style="display:inline-block;padding:8px 12px;border:1px solid #ddd;border-radius:10px;text-decoration:none;">
           Открыть новую сессию (отдельная вкладка)
        </a>
        """,
        unsafe_allow_html=True,
    )


def get_user_by_sid(db, sid: str) -> User | None:
    sess = db.query(UserSession).filter(UserSession.id == sid).first()
    if not sess:
        return None
    sess.last_seen = datetime.now(timezone.utc)
    db.commit()
    return sess.user


def set_sid_user(db, sid: str, user: User):
    old = db.query(UserSession).filter(UserSession.id == sid).first()
    if old:
        old.user_id = user.id
        old.last_seen = datetime.now(timezone.utc)
    else:
        db.add(UserSession(id=sid, user_id=user.id))
    db.commit()


def clear_sid_user(db, sid: str):
    sess = db.query(UserSession).filter(UserSession.id == sid).first()
    if sess:
        db.delete(sess)
        db.commit()


# ---------------------------
# Helpers: время / открытость
# ---------------------------

def _hhmm_to_minutes(s: str, default_minutes: int) -> int:
    try:
        parts = (s or "").strip().split(":")
        if len(parts) != 2:
            return default_minutes
        h = int(parts[0])
        m = int(parts[1])
        if not (0 <= h <= 23 and 0 <= m <= 59):
            return default_minutes
        return h * 60 + m
    except Exception:
        return default_minutes


def _now_minutes() -> int:
    now = datetime.now()
    return now.hour * 60 + now.minute


def is_within_open_hours(settings: CanteenSettings) -> bool:
    now_m = _now_minutes()
    open_m = _hhmm_to_minutes(getattr(settings, "open_time", "08:00"), 8 * 60)
    close_m = _hhmm_to_minutes(getattr(settings, "close_time", "17:00"), 17 * 60)
    return open_m <= now_m < close_m


def minutes_to_close(settings: CanteenSettings) -> int:
    now_m = _now_minutes()
    close_m = _hhmm_to_minutes(getattr(settings, "close_time", "17:00"), 17 * 60)
    return close_m - now_m


def current_slot(settings: CanteenSettings) -> str:
    now_m = _now_minutes()
    open_m = _hhmm_to_minutes(getattr(settings, "open_time", "08:00"), 8 * 60)
    b_end = _hhmm_to_minutes(getattr(settings, "breakfast_end", "12:00"), 12 * 60)
    l_end = _hhmm_to_minutes(getattr(settings, "lunch_end", "15:00"), 15 * 60)
    close_m = _hhmm_to_minutes(getattr(settings, "close_time", "17:00"), 17 * 60)

    if now_m < open_m:
        return "BREAKFAST"
    if now_m < b_end:
        return "BREAKFAST"
    if now_m < l_end:
        return "LUNCH"
    if now_m < close_m:
        return "DINNER"
    return "DINNER"


def current_weekday_index() -> int | None:
    wd = datetime.now().weekday()
    if 0 <= wd <= 4:
        return wd
    return None


# ---------------------------
# UI helpers
# ---------------------------

def format_money(x: float) -> str:
    return f"{int(x)} тг" if float(x).is_integer() else f"{x:.2f} тг"


def get_settings(db) -> CanteenSettings:
    s = db.query(CanteenSettings).filter(CanteenSettings.id == 1).first()
    if not s:
        s = CanteenSettings(
            id=1,
            is_open=True,
            open_time="08:00",
            breakfast_end="12:00",
            lunch_end="15:00",
            close_time="17:00",
        )
        db.add(s)
        db.commit()
    return s


def require_cart():
    if "cart" not in st.session_state:
        st.session_state["cart"] = {}  # item_id(int) -> qty(int)


def cart_positions_count() -> int:
    require_cart()
    return sum(int(v) for v in st.session_state["cart"].values())


def cart_total(db) -> float:
    require_cart()
    total = 0.0
    for item_id, qty in st.session_state["cart"].items():
        it = db.query(MenuItem).filter(MenuItem.id == int(item_id)).first()
        if it:
            total += float(it.price) * int(qty)
    return total


def cart_to_items_json(db) -> str:
    require_cart()
    items = []
    for item_id, qty in st.session_state["cart"].items():
        it = db.query(MenuItem).filter(MenuItem.id == int(item_id)).first()
        if not it:
            continue
        items.append(
            {"item_id": int(it.id), "name": it.name, "qty": int(qty), "price": float(it.price)}
        )
    return json.dumps(items, ensure_ascii=False)


def parse_items(items_json: str):
    try:
        return json.loads(items_json or "[]")
    except Exception:
        return []
# ---------------------------
# Рекомендации ("вам может понравиться")
# ---------------------------

def _pick_recommendations(
    db,
    current_item: MenuItem | None,
    exclude_ids: set[int],
    limit: int = 6,
) -> list[MenuItem]:
    """
    Простая рекомендация:
    1) по той же категории, что текущее блюдо
    2) если мало — добиваем напитками
    3) если всё равно мало — добиваем любыми активными
    """
    out: list[MenuItem] = []
    used = set(exclude_ids)

    def push(items: list[MenuItem]):
        for x in items:
            if len(out) >= limit:
                return
            if int(x.id) in used:
                continue
            used.add(int(x.id))
            out.append(x)

    # 1) same category
    if current_item:
        cat = canon_category(current_item.category)
        same = (
            db.query(MenuItem)
            .filter(MenuItem.is_active == True, MenuItem.stock > 0)
            .all()
        )
        same = [x for x in same if canon_category(x.category) == cat]
        # небольшая "случайность", чтобы не было всегда одинаково
        random.shuffle(same)
        push(same)

    # 2) drinks
    drinks = (
        db.query(MenuItem)
        .filter(MenuItem.is_active == True, MenuItem.stock > 0)
        .all()
    )
    drinks = [x for x in drinks if canon_category(x.category) == "Напитки"]
    random.shuffle(drinks)
    push(drinks)

    # 3) any
    any_items = (
        db.query(MenuItem)
        .filter(MenuItem.is_active == True, MenuItem.stock > 0)
        .all()
    )
    random.shuffle(any_items)
    push(any_items)

    return out[:limit]


def _render_reco_block(db, title: str, items: list[MenuItem], key_prefix: str):
    if not items:
        return
    st.markdown(f"### {title}")
    for it in items:
        qty_in_cart = int(st.session_state["cart"].get(int(it.id), 0))

        st.markdown("<div class='sc-card'>", unsafe_allow_html=True)
        st.markdown(
            f"""
            <div class="sc-title">{it.name}</div>
            <div class="sc-sub">{format_money(float(it.price))} • остаток: {it.stock}{' • в корзине: '+str(qty_in_cart) if qty_in_cart else ''}</div>
            """,
            unsafe_allow_html=True,
        )

        a, b, c = st.columns([3, 2, 2])
        with a:
            if st.button("Подробнее", key=f"{key_prefix}_more_{it.id}", use_container_width=True):
                st.session_state["dish_id"] = int(it.id)
                go("dish")
        with b:
            if st.button("−", key=f"{key_prefix}_sub_{it.id}", disabled=(qty_in_cart <= 0), use_container_width=True):
                new_qty = qty_in_cart - 1
                if new_qty <= 0:
                    st.session_state["cart"].pop(int(it.id), None)
                else:
                    st.session_state["cart"][int(it.id)] = new_qty
                st.rerun()
        with c:
            if st.button("+", key=f"{key_prefix}_add_{it.id}", disabled=(qty_in_cart >= int(it.stock)), use_container_width=True):
                st.session_state["cart"][int(it.id)] = qty_in_cart + 1
                st.rerun()

        st.markdown("</div>", unsafe_allow_html=True)


# ---------------------------
# Theme / CSS
# ---------------------------

def apply_theme():
    theme = st.session_state.get("theme", "dark")
    if theme not in ("light", "dark"):
        theme = "dark"
        st.session_state["theme"] = "dark"

    if theme == "dark":
        bg = "#0b0f1a"
        card = "rgba(255,255,255,0.04)"
        text = "#f3f4f6"
        sub = "rgba(243,244,246,0.70)"
        border = "rgba(255,255,255,0.10)"
        primary = "#4f8cff"
        danger = "#ff5c7a"
    else:
        bg = "#ffffff"
        card = "#ffffff"
        text = "#111827"
        sub = "#6b7280"
        border = "rgba(0,0,0,0.10)"
        primary = "#0f62fe"
        danger = "#e11d48"

    st.markdown(
        f"""
        <style>
          :root {{
            --bg: {bg};
            --card: {card};
            --text: {text};
            --sub: {sub};
            --border: {border};
            --primary: {primary};
            --danger: {danger};
          }}

          .stApp {{
            background: var(--bg);
            color: var(--text);
          }}

          .block-container {{
            padding-bottom: 120px;
            max-width: 980px;
          }}

          header[data-testid="stHeader"] {{
            background: transparent;
          }}

          /* убираем "якорь/значок" возле заголовков */
          a.header-anchor,
          a[aria-label="Heading anchor"] {{
            display: none !important;
          }}
          [data-testid="stHeaderActionElements"] {{
            display: none !important;
          }}

          /* скрыть меню и футер Streamlit */
          #MainMenu {{
            display: none !important;
          }}
          footer {{
            visibility: hidden !important;
          }}

          .sc-card {{
            border: 1px solid var(--border);
            border-radius: 18px;
            padding: 14px 14px;
            background: var(--card);
            margin: 12px 0;
            backdrop-filter: blur(8px);
          }}

          .sc-title {{
            font-weight: 850;
            font-size: 16px;
            margin: 0;
            letter-spacing: 0.2px;
          }}

          .sc-sub {{
            color: var(--sub);
            font-size: 12px;
            margin-top: 4px;
          }}

          /* нижняя навигация */
          .sc-nav-wrap {{
            position: fixed;
            left: 0; right: 0; bottom: 0;
            background: var(--bg);
            border-top: 1px solid var(--border);
            z-index: 9999;
            padding: 10px 10px;
          }}
          .sc-nav-inner {{
            max-width: 980px;
            margin: 0 auto;
          }}

          /* кнопки */
          .stButton > button {{
            border-radius: 14px !important;
            font-weight: 800 !important;
            border: 1px solid var(--border) !important;
            background: transparent !important;
            color: var(--text) !important;
            padding: 0.55rem 0.9rem !important;
          }}
          .stButton > button:hover {{
            border-color: rgba(255,255,255,0.22) !important;
          }}

          button[kind="primary"] {{
            background: var(--primary) !important;
            border-color: var(--primary) !important;
            color: white !important;
          }}
          button[kind="secondary"] {{
            background: transparent !important;
            border-color: var(--border) !important;
            color: var(--text) !important;
          }}

          /* поля ввода/селекты */
          div[data-baseweb="input"] input,
          div[data-baseweb="textarea"] textarea {{
            border-radius: 14px !important;
          }}
          div[data-baseweb="select"] > div {{
            border-radius: 14px !important;
          }}

          /* expander */
          div[data-testid="stExpander"] {{
            border: 1px solid rgba(255,255,255,0.10) !important;
            border-radius: 16px !important;
            overflow: hidden;
          }}

          /* маленькие кнопки +/- */
          .sc-mini .stButton > button {{
            padding: 0.45rem 0.7rem !important;
            border-radius: 14px !important;
            font-size: 18px !important;
            line-height: 1 !important;
          }}
        </style>
        """,
        unsafe_allow_html=True,
    )







# ---------------------------
# Навигация
# ---------------------------

def ensure_view():
    if "view" not in st.session_state:
        st.session_state["view"] = "home"
    allowed = ("home", "menu", "dish", "cart", "orders", "profile", "settings")
    if st.session_state["view"] not in allowed:
        st.session_state["view"] = "home"


def go(view: str):
    st.session_state["view"] = view
    st.rerun()


def bottom_nav_buttons(cart_count: int):
    st.markdown("<div class='sc-nav-wrap'><div class='sc-nav-inner'>", unsafe_allow_html=True)
    c1, c2, c3, c4, c5, c6 = st.columns([1, 1, 1, 1, 1, 1])

    def label(name: str, is_active: bool, badge: int | None = None) -> str:
        base = f"{name}"
        if badge and badge > 0:
            base = f"{name} ({badge})"
        return ("✅ " + base) if is_active else base

    with c1:
        if st.button(label("Главная", st.session_state["view"] == "home"), use_container_width=True, key="nav_home"):
            go("home")
    with c2:
        if st.button(label("Меню", st.session_state["view"] in ("menu", "dish")), use_container_width=True, key="nav_menu"):
            go("menu")
    with c3:
        if st.button(label("Корзина", st.session_state["view"] == "cart", cart_count), use_container_width=True, key="nav_cart"):
            go("cart")
    with c4:
        if st.button(label("Заказы", st.session_state["view"] == "orders"), use_container_width=True, key="nav_orders"):
            go("orders")
    with c5:
        if st.button(label("Профиль", st.session_state["view"] == "profile"), use_container_width=True, key="nav_profile"):
            go("profile")
    with c6:
        if st.button(label("Настройки", st.session_state["view"] == "settings"), use_container_width=True, key="nav_settings"):
            go("settings")

    st.markdown("</div></div>", unsafe_allow_html=True)


def cart_float_bar(db):
    require_cart()
    if not st.session_state["cart"]:
        return
    total = cart_total(db)
    positions = cart_positions_count()
    st.markdown("<div class='sc-cart-float'><div class='sc-cart-float-inner'>", unsafe_allow_html=True)
    st.markdown(
        f"""
        <div class="sc-card sc-accent">
          <div class="sc-title" style="color:white;">Корзина • {format_money(float(total))}</div>
          <div class="sc-sub" style="color:white;opacity:0.9;">{positions} позиций • самовывоз</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button("Открыть корзину", key="float_to_cart", use_container_width=True):
        go("cart")
    st.markdown("</div></div>", unsafe_allow_html=True)


# ---------------------------
# Auth
# ---------------------------

def login_screen(db, sid: str):
    apply_theme()
    st.title("Умная столовая — вход")

    # Скрываем дев-блоки визуально
    if SHOW_DEV_LOGIN_HINTS:
        open_new_session_link()
        st.write("")
        with st.expander("Тестовые аккаунты (потом поменяем)", expanded=True):
            st.write("- admin / admin123 (Админ)")
            st.write("- cook / cook123 (Повар)")
            st.write("- user / user123 (Пользователь)")

    username = st.text_input("Логин", key="login_username")
    password = st.text_input("Пароль", type="password", key="login_password")

    st.write("")  # небольшой воздух

    if st.button("Войти", use_container_width=True):
        u = db.query(User).filter(User.username == username.strip()).first()
        if not u:
            st.error("Неверный логин или пароль.")
            return
        if not verify_password(password, u.password_hash):
            st.error("Неверный логин или пароль.")
            return

        set_sid_user(db, sid, u)
        st.session_state["view"] = "home"
        st.rerun()



def logout_button(db, sid: str):
    if st.sidebar.button("Выйти из аккаунта"):
        clear_sid_user(db, sid)
        st.session_state.clear()
        st.rerun()


# ---------------------------
# Admin / Cook (как было)
# ---------------------------

def _option_label(it: MenuItem) -> str:
    return f"{it.id} — {it.name}"


def admin_menu_planner(db):
    st.subheader("Недельное меню (ПН–ПТ) • 3 варианта")
    st.caption("План задаёт, какие блюда показывать пользователю по дню недели и по слоту.")

    all_items = db.query(MenuItem).order_by(MenuItem.id.asc()).all()
    options = [_option_label(it) for it in all_items if it.is_active]
    label_to_id = {lbl: int(lbl.split("—")[0].strip()) for lbl in options}

    if not options:
        st.info("Нет активных блюд. Сначала добавь блюда ниже.")
        return

    tabs = st.tabs(["Вариант 1", "Вариант 2", "Вариант 3"])
    for idx, tab in enumerate(tabs, start=1):
        with tab:
            v = idx
            day_names = [name for _, name in WEEKDAYS]
            day = st.selectbox("День недели", day_names, index=0, key=f"plan_day_v{v}")
            weekday = day_names.index(day)

            def get_selected_for(slot_code: str) -> list[int]:
                rows = (
                    db.query(MenuPlan)
                    .filter(MenuPlan.variant == v, MenuPlan.weekday == weekday, MenuPlan.slot == slot_code)
                    .all()
                )
                return [r.item_id for r in rows]

            def ids_to_labels(ids: list[int]) -> list[str]:
                out = []
                for it in all_items:
                    if it.is_active and it.id in ids:
                        out.append(_option_label(it))
                return out

            selected_breakfast = ids_to_labels(get_selected_for("BREAKFAST"))
            selected_lunch = ids_to_labels(get_selected_for("LUNCH"))
            selected_dinner = ids_to_labels(get_selected_for("DINNER"))

            st.markdown("### Завтрак")
            b_sel = st.multiselect("Блюда", options=options, default=selected_breakfast, key=f"bsel_v{v}_{weekday}")

            st.markdown("### Обед")
            l_sel = st.multiselect("Блюда", options=options, default=selected_lunch, key=f"lsel_v{v}_{weekday}")

            st.markdown("### Ужин")
            d_sel = st.multiselect("Блюда", options=options, default=selected_dinner, key=f"dsel_v{v}_{weekday}")

            if st.button("Сохранить меню на этот день", key=f"save_plan_v{v}_{weekday}", use_container_width=True):
                for slot_code, selection in [("BREAKFAST", b_sel), ("LUNCH", l_sel), ("DINNER", d_sel)]:
                    db.query(MenuPlan).filter(
                        MenuPlan.variant == v,
                        MenuPlan.weekday == weekday,
                        MenuPlan.slot == slot_code,
                    ).delete()
                    for lbl in selection:
                        db.add(MenuPlan(variant=v, weekday=weekday, slot=slot_code, item_id=label_to_id[lbl]))
                db.commit()
                st.success("Сохранено.")
                st.rerun()
def admin_users_panel(db, current_user: User):
    st.subheader("Пользователи")
    st.caption("Создание аккаунтов, смена ролей, сброс пароля. Пароли хранятся в виде хэша.")

    # ---------- Создание пользователя ----------
    with st.expander("➕ Добавить пользователя", expanded=True):
        with st.form("create_user_form"):
            username = st.text_input("Логин (уникальный)", placeholder="например: ivan")
            display_name = st.text_input("Отображаемое имя (необязательно)", placeholder="например: Иван Иванов")
            role = st.selectbox("Роль", ["user", "cook", "admin"], index=0)
            password = st.text_input("Пароль", type="password", placeholder="минимум 4 символа")
            menu_variant = st.selectbox("Вариант меню (для user)", [1, 2, 3], index=0)

            submitted = st.form_submit_button("Создать", use_container_width=True, type="primary")

        if submitted:
            u = (username or "").strip()
            p = (password or "").strip()

            if not u:
                st.error("Логин не должен быть пустым.")
                return
            if len(p) < 4:
                st.error("Пароль слишком короткий (минимум 4 символа).")
                return

            exists = db.query(User).filter(User.username == u).first()
            if exists:
                st.error("Такой логин уже существует.")
                return

            new_user = User(
                username=u,
                display_name=(display_name.strip() or None),
                role=role,
                password_hash=hash_password(p),
            )
            # menu_variant есть не всегда — поэтому аккуратно
            if hasattr(new_user, "menu_variant") and role == "user":
                new_user.menu_variant = int(menu_variant)

            db.add(new_user)
            db.commit()
            st.success(f"Пользователь создан: {u} ({role})")
            st.rerun()

    st.divider()

    # ---------- Список и управление ----------
    users = db.query(User).order_by(User.id.asc()).all()

    # защитимся: сколько админов
    admins_count = sum(1 for x in users if x.role == "admin")

    for u in users:
        title = f"{u.username} • {u.role}" + (f" • {u.display_name}" if u.display_name else "")
        with st.expander(title, expanded=False):
            c1, c2 = st.columns([2, 1])

            with c1:
                new_dn = st.text_input("Имя", value=u.display_name or "", key=f"dn_{u.id}")
                new_role = st.selectbox("Роль", ["user", "cook", "admin"], index=["user","cook","admin"].index(u.role),
                                        key=f"role_{u.id}")

                if hasattr(u, "menu_variant"):
                    mv = int(getattr(u, "menu_variant") or 1)
                    mv_new = st.selectbox("Вариант меню (для user)", [1,2,3], index=[1,2,3].index(mv),
                                          key=f"mv_{u.id}")
                else:
                    mv_new = None

                if st.button("Сохранить изменения", key=f"save_{u.id}", use_container_width=True):
                    u.display_name = new_dn.strip() or None

                    # нельзя убрать последнего админа
                    if u.role == "admin" and new_role != "admin" and admins_count <= 1:
                        st.error("Нельзя снять роль с последнего администратора.")
                    else:
                        u.role = new_role
                        if hasattr(u, "menu_variant") and new_role == "user":
                            u.menu_variant = int(mv_new or 1)
                        db.commit()
                        st.success("Сохранено.")
                        st.rerun()

                st.write("")
                st.markdown("**Сброс пароля**")
                new_pass = st.text_input("Новый пароль", type="password", key=f"pass_{u.id}")
                if st.button("Обновить пароль", key=f"pass_btn_{u.id}", use_container_width=True):
                    if len((new_pass or "").strip()) < 4:
                        st.error("Пароль слишком короткий (минимум 4 символа).")
                    else:
                        u.password_hash = hash_password(new_pass.strip())
                        db.commit()
                        st.success("Пароль обновлён.")
                        st.rerun()

            with c2:
                st.markdown("**Опасная зона**")

                # нельзя удалить себя
                can_delete = (u.id != current_user.id)

                # нельзя удалить последнего админа
                if u.role == "admin" and admins_count <= 1:
                    can_delete = False

                if st.button("Удалить пользователя", key=f"del_{u.id}",
                             use_container_width=True, disabled=not can_delete):
                    # удаляем сессии пользователя, чтобы не было висячих записей
                    db.query(UserSession).filter(UserSession.user_id == u.id).delete()
                    db.delete(u)
                    db.commit()
                    st.success("Пользователь удалён.")
                    st.rerun()

                if u.id == current_user.id:
                    st.caption("Нельзя удалить текущего пользователя.")
                if u.role == "admin" and admins_count <= 1:
                    st.caption("Нельзя удалить последнего администратора.")


def admin_screen(db, current_user: User):
    st.header("Панель Админа")
    settings = get_settings(db)

    st.subheader("График")
    is_open = st.toggle("Столовая включена", value=bool(settings.is_open))
    c1, c2 = st.columns(2)
    with c1:
        open_time = st.text_input("Открытие", value=settings.open_time)
        breakfast_end = st.text_input("Конец завтрака", value=settings.breakfast_end)
    with c2:
        lunch_end = st.text_input("Конец обеда", value=settings.lunch_end)
        close_time = st.text_input("Закрытие", value=settings.close_time)

    if st.button("Сохранить", use_container_width=True):
        settings.is_open = bool(is_open)
        settings.open_time = open_time.strip() or "08:00"
        settings.breakfast_end = breakfast_end.strip() or "12:00"
        settings.lunch_end = lunch_end.strip() or "15:00"
        settings.close_time = close_time.strip() or "17:00"
        db.commit()
        st.success("Сохранено.")
        st.rerun()

    st.divider()
    admin_menu_planner(db)
    st.divider()
    admin_users_panel(db, current_user)



def locker_free_codes(db) -> list[str]:
    rows = (
        db.query(LockerCell)
        .filter(LockerCell.status == "FREE")
        .order_by(LockerCell.code.asc())
        .all()
    )
    return [c.code for c in rows]


def locker_set(db, code: str, status: str, order_id: int | None):
    cell = db.query(LockerCell).filter(LockerCell.code == code).first()
    if not cell:
        raise ValueError(f"Ячейка {code} не найдена")

    if status == "OCCUPIED":
        if cell.status != "FREE":
            raise ValueError(f"Ячейка {code} уже занята")
        cell.status = "OCCUPIED"
        cell.current_order_id = int(order_id) if order_id else None
    else:
        # FREE
        if order_id is None or cell.current_order_id == int(order_id):
            cell.status = "FREE"
            cell.current_order_id = None

    # чтобы не ловить предупреждение utcnow, можно так:
    cell.updated_at = datetime.now(timezone.utc)
    db.commit()


def cook_screen(db, current_user: User):
    st.header("Панель Повара")

    def render_orders(title: str, status: str):
        orders = (
            db.query(Order)
            .filter(Order.status == status)
            .order_by(Order.created_at.asc())
            .all()
        )

        st.subheader(title)
        if not orders:
            st.info("Нет заказов.")
            return

        for o in orders:
            items = parse_items(o.items_json)

            with st.expander(
                f"Заказ #{o.id} • {o.customer_username} • {format_money(float(o.total_price))} • к {o.desired_time or '-'}"
            ):
                for it in items:
                    st.write(f"- {it.get('name','-')} × {it.get('qty', 0)}")

                if status == "NEW":
                    if st.button("Принять", key=f"acc_{o.id}", use_container_width=True):
                        o.status = "ACCEPTED"
                        o.updated_by = current_user.username
                        db.commit()
                        st.rerun()

                elif status == "ACCEPTED":
                    if st.button("READY", key=f"ready_{o.id}", use_container_width=True):
                        o.status = "READY"
                        o.updated_by = current_user.username
                        db.commit()
                        st.rerun()

                elif status == "READY":
                    free_codes = locker_free_codes(db)
                    if not free_codes:
                        st.warning("Нет свободных ячеек постамата (A1–A10 заняты).")
                    else:
                        cell = st.selectbox("Свободная ячейка", free_codes, key=f"cell_{o.id}")
                        if st.button("В постамат", key=f"locker_{o.id}", use_container_width=True):
                            try:
                                locker_set(db, cell, "OCCUPIED", o.id)

                                pin = str(random.randint(1000, 9999))
                                o.status = "IN_LOCKER"
                                o.locker_cell = cell
                                o.pickup_pin = pin
                                o.updated_by = current_user.username
                                db.commit()

                                st.success(f"Ячейка {cell}, PIN {pin}")
                                st.rerun()
                            except Exception as e:
                                st.error(str(e))
                                st.rerun()

                elif status == "IN_LOCKER":
                    st.write(f"Ячейка: **{o.locker_cell}** • PIN: **{o.pickup_pin}**")
                    if st.button("Выдано", key=f"picked_{o.id}", use_container_width=True):
                        # освобождаем ячейку
                        if o.locker_cell:
                            locker_set(db, o.locker_cell, "FREE", o.id)

                        o.status = "PICKED_UP"
                        o.updated_by = current_user.username
                        db.commit()
                        st.rerun()

    render_orders("Новые", "NEW")
    render_orders("В работе", "ACCEPTED")
    render_orders("Готово", "READY")
    render_orders("В постамате", "IN_LOCKER")



def locker_set(db, code: str, status: str, order_id: int | None):
    cell = db.query(LockerCell).filter(LockerCell.code == code).first()
    if not cell:
        raise ValueError(f"Ячейка {code} не найдена")

    if status == "OCCUPIED":
        if cell.status != "FREE":
            raise ValueError(f"Ячейка {code} уже занята")
        cell.status = "OCCUPIED"
        cell.current_order_id = int(order_id) if order_id else None
    else:
        # FREE
        # освобождаем только если это тот же заказ (или order_id не задан)
        if order_id is None or cell.current_order_id == int(order_id):
            cell.status = "FREE"
            cell.current_order_id = None

    cell.updated_at = datetime.utcnow()
    db.commit()


# ---------------------------
# User pages
# ---------------------------

def _get_plan_item_ids(db, variant: int, weekday: int, slot: str) -> list[int]:
    rows = (
        db.query(MenuPlan)
        .filter(MenuPlan.variant == int(variant), MenuPlan.weekday == int(weekday), MenuPlan.slot == slot)
        .all()
    )
    return [r.item_id for r in rows]


def user_home_page(db, user: User):
    settings = get_settings(db)
    st.title("Главная")

    if not settings.is_open:
        st.warning("Столовая выключена админом.")
    else:
        if is_within_open_hours(settings):
            mins_left = minutes_to_close(settings)
            st.success(f"Столовая открыта • до закрытия {max(0, mins_left)} мин.")
        else:
            st.warning(f"Сейчас нерабочее время. График: {settings.open_time}–{settings.close_time}")

    st.write("")
    st.write("")

    # кнопки вертикально, чтобы не слипались
    if st.button("Открыть меню", use_container_width=True, key="home_to_menu"):
        go("menu")

    st.write("")

    if st.button("Открыть корзину", use_container_width=True, key="home_to_cart"):
        go("cart")



def _open_dish(it_id: int):
    st.session_state["dish_id"] = int(it_id)
    go("dish")


def _slot_categories(items: list[MenuItem]) -> list[str]:
    cats_present = []
    for c in CATEGORY_ORDER:
        for it in items:
            if canon_category(it.category) == c:
                cats_present.append(c)
                break
    return cats_present


def _get_items_for_slot(db, user: User, weekday: int, slot: str) -> list[MenuItem]:
    variant = int(getattr(user, "menu_variant", 1) or 1)
    plan_item_ids = _get_plan_item_ids(db, variant, weekday, slot)

    items_query = db.query(MenuItem).filter(MenuItem.is_active == True, MenuItem.stock > 0)
    if plan_item_ids:
        items_query = items_query.filter(MenuItem.id.in_(plan_item_ids))
    else:
        items_query = items_query.filter(MenuItem.id == -1)

    return items_query.order_by(MenuItem.id.asc()).all()


def _render_category_chips(slot_code: str, cats: list[str]) -> str:
    key = f"slot_cat_{slot_code}"
    if key not in st.session_state:
        st.session_state[key] = cats[0] if cats else "Другое"
    if st.session_state[key] not in cats and cats:
        st.session_state[key] = cats[0]
    return st.session_state[key]


def _set_category(slot_code: str, cat: str):
    st.session_state[f"slot_cat_{slot_code}"] = cat
    st.rerun()


def _render_items_list(db, items: list[MenuItem], slot_code: str, cat: str, prefix: str):
    shown = [it for it in items if canon_category(it.category) == cat]
    if not shown:
        st.caption("Нет блюд в этой категории.")
        return

    for it in shown:
        qty_in_cart = int(st.session_state["cart"].get(int(it.id), 0))
        cat_key = key_slug(cat)

        st.markdown("<div class='sc-card'>", unsafe_allow_html=True)

        left, right = st.columns([1.2, 3.8], vertical_alignment="top")
        with left:
            if getattr(it, "image_url", None):
                try:
                    st.image(it.image_url, use_container_width=True)
                except Exception:
                    st.caption("Фото недоступно")
            else:
                st.caption("Нет фото")

        with right:
            desc = (getattr(it, "description", None) or "").strip()
            short_desc = desc[:110] + ("…" if len(desc) > 110 else "")
            st.markdown(f"<div class='sc-title'>{it.name}</div>", unsafe_allow_html=True)
            st.markdown(
                f"<div class='sc-sub'>{format_money(float(it.price))} • остаток: {it.stock}"
                + (f" • в корзине: {qty_in_cart}" if qty_in_cart else "")
                + "</div>",
                unsafe_allow_html=True,
            )
            if short_desc:
                st.caption(short_desc)

            c1, c2, c3 = st.columns([3, 1, 1], vertical_alignment="center")
            with c1:
                if st.button("Подробнее", key=f"{prefix}_more_{slot_code}_{cat_key}_{it.id}", use_container_width=True):
                    _open_dish(int(it.id))
            with c2:
                st.markdown("<div class='sc-mini'>", unsafe_allow_html=True)
                if st.button("−", key=f"{prefix}_sub_{slot_code}_{cat_key}_{it.id}",
                             disabled=(qty_in_cart <= 0), use_container_width=True, type="secondary"):
                    new_qty = qty_in_cart - 1
                    if new_qty <= 0:
                        st.session_state["cart"].pop(int(it.id), None)
                    else:
                        st.session_state["cart"][int(it.id)] = new_qty
                    st.rerun()
                st.markdown("</div>", unsafe_allow_html=True)
            with c3:
                st.markdown("<div class='sc-mini'>", unsafe_allow_html=True)
                if st.button("+", key=f"{prefix}_add_{slot_code}_{cat_key}_{it.id}",
                             disabled=(qty_in_cart >= int(it.stock)), use_container_width=True, type="primary"):
                    st.session_state["cart"][int(it.id)] = qty_in_cart + 1
                    st.rerun()
                st.markdown("</div>", unsafe_allow_html=True)

        st.markdown("</div>", unsafe_allow_html=True)





def user_menu_page(db, user: User):
    st.title("Меню")
    require_cart()

    wd = current_weekday_index()
    if wd is None:
        wd = 0  # если выходной — показываем понедельник (чтобы не было пусто)

    st.write("")  # небольшой отступ

    tabs = st.tabs(["Завтрак", "Обед", "Ужин"])
    slot_map = [("BREAKFAST", "Завтрак"), ("LUNCH", "Обед"), ("DINNER", "Ужин")]

    for tab, (slot_code, slot_label) in zip(tabs, slot_map):
        with tab:
            items = _get_items_for_slot(db, user, wd, slot_code)

            if not items:
                st.info("Нет блюд для этого слота.")
                continue

            cats = _slot_categories(items)
            if not cats:
                st.info("Нет блюд по категориям.")
                continue

            # вместо “чипов-кнопок” — нормальный горизонтальный radio
            key = f"cat_pick_{slot_code}"
            if key not in st.session_state:
                st.session_state[key] = cats[0]

            if st.session_state[key] not in cats:
                st.session_state[key] = cats[0]

            active_cat = st.radio(
                "Категория",
                options=cats,
                index=cats.index(st.session_state[key]),
                horizontal=True,
                key=key,
                label_visibility="collapsed",
            )

            _render_items_list(db, items, slot_code, active_cat, prefix="main")
            st.write("")




def user_dish_page(db, user: User):
    st.title("Блюдо")

    dish_id = int(st.session_state.get("dish_id", 0) or 0)
    it = db.query(MenuItem).filter(MenuItem.id == dish_id).first()
    if not it:
        st.error("Блюдо не найдено.")
        if st.button("Назад в меню", use_container_width=True):
            go("menu")
        return

    if st.button("← Назад в меню", use_container_width=True, key="dish_back"):
        go("menu")

    qty_in_cart = int(st.session_state["cart"].get(int(it.id), 0))

    st.markdown("<div class='sc-card'>", unsafe_allow_html=True)
    if getattr(it, "image_url", None):
        try:
            st.image(it.image_url, use_container_width=True)
        except Exception:
            st.info("Картинка есть, но не удалось загрузить по ссылке.")
    else:
        st.info("Картинка пока не добавлена (нормально для MVP).")

    st.markdown(f"<div class='sc-title'>{it.name}</div>", unsafe_allow_html=True)
    st.markdown(
        f"<div class='sc-sub'>{format_money(float(it.price))} • остаток: {it.stock}</div>",
        unsafe_allow_html=True,
    )

    desc = (getattr(it, "description", None) or "").strip()
    if desc:
        st.write(desc)
    else:
        st.caption("Описание пока не заполнено.")

    kcal = getattr(it, "kcal", None)
    p = getattr(it, "protein", None)
    f = getattr(it, "fat", None)
    c = getattr(it, "carbs", None)
    if any(v is not None for v in [kcal, p, f, c]):
        st.markdown("**КБЖУ (примерно):**")
        line = []
        if kcal is not None:
            line.append(f"Ккал: {int(kcal)}")
        if p is not None:
            line.append(f"Б: {float(p)}")
        if f is not None:
            line.append(f"Ж: {float(f)}")
        if c is not None:
            line.append(f"У: {float(c)}")
        st.write(" • ".join(line))
    else:
        st.caption("КБЖУ пока не заполнено.")
    st.divider()
    recos = _pick_recommendations(
        db,
        current_item=it,
        exclude_ids={int(it.id)} | set(int(x) for x in st.session_state["cart"].keys()),
        limit=6,
    )
    _render_reco_block(db, "Вам может понравиться", recos, key_prefix=f"dish_reco_{it.id}")

    st.write("")
    a, b, d = st.columns([2, 2, 6])
    with a:
        if st.button("−", key=f"d_sub_{it.id}", disabled=(qty_in_cart <= 0), use_container_width=True):
            new_qty = qty_in_cart - 1
            if new_qty <= 0:
                st.session_state["cart"].pop(int(it.id), None)
            else:
                st.session_state["cart"][int(it.id)] = new_qty
            st.rerun()
    with b:
        if st.button("+", key=f"d_add_{it.id}", disabled=(qty_in_cart >= int(it.stock)), use_container_width=True):
            st.session_state["cart"][int(it.id)] = qty_in_cart + 1
            st.rerun()
    with d:
        if qty_in_cart > 0:
            st.success(f"В корзине: {qty_in_cart}")
        else:
            st.info("Пока не добавлено в корзину")

    st.markdown("</div>", unsafe_allow_html=True)


def user_cart_page(db, user: User):
    settings = get_settings(db)
    st.title("Корзина")

    require_cart()
    if "confirm_pay" not in st.session_state:
        st.session_state["confirm_pay"] = False

    if not st.session_state["cart"]:
        st.info("Корзина пустая.")
        return

    for item_id in list(st.session_state["cart"].keys()):
        qty = int(st.session_state["cart"].get(int(item_id), 0))
        it = db.query(MenuItem).filter(MenuItem.id == int(item_id)).first()
        if not it:
            st.session_state["cart"].pop(int(item_id), None)
            continue

        st.markdown("<div class='sc-card'>", unsafe_allow_html=True)
        st.markdown(
            f"""
            <div class="sc-title">{it.name}</div>
            <div class="sc-sub">{format_money(float(it.price))} • остаток: {it.stock}</div>
            """,
            unsafe_allow_html=True,
        )
        a, b, c, d, e = st.columns([2, 2, 2, 3, 3])
        with a:
            if st.button("−", key=f"cart_minus_{it.id}", use_container_width=True):
                new_qty = qty - 1
                if new_qty <= 0:
                    st.session_state["cart"].pop(int(it.id), None)
                else:
                    st.session_state["cart"][int(it.id)] = new_qty
                st.rerun()
        with b:
            st.write(f"**{qty}**")
        with c:
            if st.button("+", key=f"cart_plus_{it.id}", disabled=(qty >= int(it.stock)), use_container_width=True):
                st.session_state["cart"][int(it.id)] = qty + 1
                st.rerun()
        with d:
            if st.button("Удалить", key=f"cart_rm_{it.id}", use_container_width=True):
                st.session_state["cart"].pop(int(it.id), None)
                st.rerun()
        with e:
            if st.button("Подробнее", key=f"cart_more_{it.id}", use_container_width=True):
                st.session_state["dish_id"] = int(it.id)
                go("dish")

        st.markdown("</div>", unsafe_allow_html=True)

    total = cart_total(db)
    st.subheader(f"Итого: {format_money(float(total))}")

    def _parse_hhmm_to_dt_today(hhmm: str) -> datetime:
        now0 = datetime.now()
        parts = (hhmm or "17:00").strip().split(":")
        h = int(parts[0]) if len(parts) == 2 else 17
        m = int(parts[1]) if len(parts) == 2 else 0
        return now0.replace(hour=h, minute=m, second=0, microsecond=0)

    def _ceil_dt(dt: datetime, step_min: int = 5) -> datetime:
        discard = timedelta(minutes=dt.minute % step_min, seconds=dt.second, microseconds=dt.microsecond)
        dt2 = dt - discard
        if discard:
            dt2 = dt2 + timedelta(minutes=step_min)
        return dt2.replace(second=0, microsecond=0)

    now = datetime.now()
    start_dt = _ceil_dt(now, 5)
    close_dt = _parse_hhmm_to_dt_today(settings.close_time)
    max_dt = min(now + timedelta(hours=3), close_dt)

    if max_dt <= start_dt:
        st.warning("Слишком поздно выбирать время готовности: окно заказа уже закрывается.")
        desired_time_str = None
        can_order_time = False
    else:
        options = []
        cur = start_dt
        while cur <= max_dt:
            options.append(cur.strftime("%H:%M"))
            cur += timedelta(minutes=5)

        st.caption("Время готовности: не позже чем через 3 часа и не позже закрытия столовой.")

        if "desired_time_str" not in st.session_state:
            st.session_state["desired_time_str"] = options[0]
        if st.session_state["desired_time_str"] not in options:
            st.session_state["desired_time_str"] = options[0]

        desired_time_str = st.selectbox(
            "К какому времени приготовить",
            options=options,
            index=options.index(st.session_state["desired_time_str"]),
        )
        st.session_state["desired_time_str"] = desired_time_str
        can_order_time = True

    can_order = bool(settings.is_open) and is_within_open_hours(settings) and can_order_time
    if not (bool(settings.is_open) and is_within_open_hours(settings)):
        st.info(f"Заказ недоступен сейчас. График: {settings.open_time}–{settings.close_time} или столовая выключена.")

    st.divider()
    st.divider()

    # "Что-то ещё?" — делаем упор на напитки/десерты
    exclude = set(int(x) for x in st.session_state["cart"].keys())
    base = None  # в корзине нет "одного" текущего блюда
    recos = _pick_recommendations(db, current_item=base, exclude_ids=exclude, limit=6)

    # хотим, чтобы сначала были напитки/десерты
    def _prio(x: MenuItem) -> int:
        cat = canon_category(x.category)
        if cat == "Напитки":
            return 0
        if cat == "Десерты":
            return 1
        return 2

    recos = sorted(recos, key=_prio)[:6]
    _render_reco_block(db, "Что-то ещё?", recos, key_prefix="cart_reco")

    if st.button("Оплатить / оформить заказ", disabled=not can_order, use_container_width=True):
        st.session_state["confirm_pay"] = True

    if st.session_state["confirm_pay"]:
        st.warning("Вы уверены, что хотите оплатить и оформить заказ?")
        x, y = st.columns(2)
        with x:
            if st.button("Да, оформить", use_container_width=True):
                for item_id, qty in st.session_state["cart"].items():
                    it = db.query(MenuItem).filter(MenuItem.id == int(item_id)).first()
                    if not it or int(it.stock) < int(qty):
                        st.session_state["confirm_pay"] = False
                        st.error(f"Недостаточно товара: {it.name if it else item_id}")
                        return

                for item_id, qty in st.session_state["cart"].items():
                    it = db.query(MenuItem).filter(MenuItem.id == int(item_id)).first()
                    it.stock = int(it.stock) - int(qty)

                items_json = cart_to_items_json(db)

                o = Order(
                    customer_username=user.username,
                    customer_display=user.display_name,
                    status="NEW",
                    desired_time=desired_time_str,
                    total_price=float(total),
                    items_json=items_json,
                    updated_by=user.username,
                )
                db.add(o)
                db.commit()

                st.session_state["cart"] = {}
                st.session_state["confirm_pay"] = False
                st.success(f"Заказ оформлен! №{o.id} • Время готовности: {desired_time_str}")
                go("orders")

        with y:
            if st.button("Нет, отмена", use_container_width=True):
                st.session_state["confirm_pay"] = False
                st.rerun()


def user_orders_page(db, user: User):
    st.title("Заказы")

    # Понятные статусы для пользователя
    STATUS_LABELS = {
        "NEW": "Новый (ожидает повара)",
        "ACCEPTED": "В работе (повар готовит)",
        "READY": "Готово (переносят в постамат)",
        "IN_LOCKER": "В постамате (можно забрать)",
        "PICKED_UP": "Выдано",
        "CANCELLED": "Отменён",
    }

    def label_status(code: str) -> str:
        return STATUS_LABELS.get(code, code)

    # Кнопка обновления (просто перерисовать страницу)
    if st.button("Обновить", use_container_width=True):
        st.rerun()

    my_orders = (
        db.query(Order)
        .filter(Order.customer_username == user.username)
        .order_by(Order.created_at.desc())
        .limit(50)
        .all()
    )

    if not my_orders:
        st.info("Пока нет заказов.")
        return

    # подтверждение отмены
    if "cancel_confirm_id" not in st.session_state:
        st.session_state["cancel_confirm_id"] = None

    for o in my_orders:
        status_txt = label_status(o.status)
        desired = o.desired_time or "-"
        created_str = o.created_at.strftime("%Y-%m-%d %H:%M:%S") if o.created_at else "-"

        header = f"Заказ #{o.id} • {format_money(float(o.total_price))} • к {desired} • {status_txt}"
        with st.expander(header):
            st.caption(f"Создан: {created_str}")

            # Список позиций
            items = parse_items(o.items_json)
            if items:
                for it in items:
                    st.write(f"- {it.get('name','-')} × {it.get('qty', 0)}")
            else:
                st.caption("Состав заказа пуст или не прочитался (редко).")

            st.divider()

            # Если заказ в постамате — показываем ячейку + PIN
            if o.status == "IN_LOCKER":
                st.success("Ваш заказ уже в постамате — можно забрать.")
                st.markdown(
                    f"""
                    **Ячейка:** `{o.locker_cell or '-'}`
                    
                    **PIN:** `{o.pickup_pin or '-'}`
                    """
                )
                st.caption("Подойдите к постамату, выберите ячейку (если требуется) и введите PIN.")

            elif o.status == "READY":
                st.info("Заказ готов. Повар скоро перенесёт в постамат — обновите страницу через минуту.")

            elif o.status in ("NEW", "ACCEPTED"):
                st.caption("Заказ в обработке. Если это ошибка — можно отменить, пока он ещё новый.")

            # Отмена — только если NEW
            if o.status == "NEW":
                if st.session_state["cancel_confirm_id"] == o.id:
                    st.warning("Точно отменить заказ? Остатки вернутся назад.")
                    c1, c2 = st.columns(2)
                    with c1:
                        if st.button("Да, отменить", key=f"cancel_yes_{o.id}", use_container_width=True):
                            # вернуть остатки
                            for it in items:
                                iid = it.get("item_id")
                                qty = int(it.get("qty", 0) or 0)
                                if iid and qty > 0:
                                    mi = db.query(MenuItem).filter(MenuItem.id == int(iid)).first()
                                    if mi:
                                        mi.stock = int(mi.stock) + qty

                            o.status = "CANCELLED"
                            o.updated_by = user.username
                            db.commit()

                            st.session_state["cancel_confirm_id"] = None
                            st.success("Заказ отменён.")
                            st.rerun()

                    with c2:
                        if st.button("Нет", key=f"cancel_no_{o.id}", use_container_width=True):
                            st.session_state["cancel_confirm_id"] = None
                            st.rerun()
                else:
                    if st.button("Отменить заказ", key=f"cancel_{o.id}", use_container_width=True):
                        st.session_state["cancel_confirm_id"] = o.id
                        st.rerun()



def user_profile_page(db, user: User):
    st.title("Профиль")
    st.markdown(
        f"""
        <div class="sc-card">
          <div class="sc-title">{user.display_name or user.username}</div>
          <div class="sc-sub">Логин: {user.username}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    new_dn = st.text_input("ФИО / отображаемое имя", value=user.display_name or "")
    if st.button("Сохранить имя", use_container_width=True):
        user.display_name = new_dn.strip() if new_dn.strip() else None
        db.commit()
        st.success("Сохранено.")
        st.rerun()


def user_settings_page():
    st.title("Настройки")
    theme = st.radio(
        "Тема",
        ["light", "dark"],
        horizontal=True,
        index=0 if st.session_state.get("theme", "light") == "light" else 1,
    )
    if theme != st.session_state.get("theme", "light"):
        st.session_state["theme"] = theme
        st.success("Тема применена.")
        st.rerun()


def user_app(db, user: User):
    apply_theme()
    require_cart()
    ensure_view()

    v = st.session_state["view"]

    if v == "home":
        user_home_page(db, user)
    elif v == "menu":
        user_menu_page(db, user)
        cart_float_bar(db)
    elif v == "dish":
        user_dish_page(db, user)
        cart_float_bar(db)
    elif v == "cart":
        user_cart_page(db, user)
    elif v == "orders":
        user_orders_page(db, user)
    elif v == "profile":
        user_profile_page(db, user)
    elif v == "settings":
        user_settings_page()

    bottom_nav_buttons(cart_positions_count())


# ---------------------------
# Main
# ---------------------------

def main():
    init_db()
    db = get_db()
    try:
        seed_data(db, hash_password)

        sid = ensure_sid()
        user = get_user_by_sid(db, sid)

        if user:
            st.sidebar.write(f"Пользователь: **{user.username}**")
            st.sidebar.write(f"Роль: **{user.role}**")
            logout_button(db, sid)

        if not user:
            login_screen(db, sid)
            return

        if user.role == "admin":
            apply_theme()
            admin_screen(db, user)
        elif user.role == "cook":
            apply_theme()
            cook_screen(db, user)
        else:
            user_app(db, user)

    finally:
        db.close()


if __name__ == "__main__":
    main()
