import os
from datetime import datetime, timezone
from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    DateTime,
    Boolean,
    Float,
    Text,
    ForeignKey,
)
from sqlalchemy.orm import declarative_base, sessionmaker, relationship


Base = declarative_base()


def _db_path() -> str:
    # база рядом с файлами проекта
    return os.path.join(os.path.dirname(__file__), "canteen.db")


DATABASE_URL = f"sqlite:///{_db_path()}"
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db():
    return SessionLocal()


# ---------------------------
# Models
# ---------------------------

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(64), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False)  # admin / cook / user
    display_name = Column(String(120), nullable=True)
    menu_variant = Column(Integer, nullable=False, default=1)  # 1..3
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    sessions = relationship("UserSession", back_populates="user", cascade="all, delete-orphan")


class UserSession(Base):
    """
    Сессия привязана к sid в URL (?sid=...).
    Благодаря этому разные вкладки могут иметь разные sid => разные роли.
    """
    __tablename__ = "user_sessions"

    id = Column(String(64), primary_key=True)  # sid (uuid hex)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    last_seen = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    user = relationship("User", back_populates="sessions")


class CanteenSettings(Base):
    __tablename__ = "canteen_settings"

    id = Column(Integer, primary_key=True)  # всегда 1
    is_open = Column(Boolean, default=True, nullable=False)

    # график
    open_time = Column(String(10), default="08:00", nullable=False)
    breakfast_end = Column(String(10), default="12:00", nullable=False)
    lunch_end = Column(String(10), default="15:00", nullable=False)
    close_time = Column(String(10), default="17:00", nullable=False)


class MenuItem(Base):
    __tablename__ = "menu_items"

    id = Column(Integer, primary_key=True)

    name = Column(String(200), nullable=False)
    category = Column(String(80), nullable=True)  # каши/супы/мясо/гарниры/салаты/выпечка/напитки/десерты
    price = Column(Float, nullable=False, default=0.0)
    stock = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)

    # доп. поля для карточки блюда (не обязательно заполнять, но удобно)
    description = Column(Text, nullable=True)
    kcal = Column(Integer, nullable=True)
    protein = Column(Float, nullable=True)
    fat = Column(Float, nullable=True)
    carbs = Column(Float, nullable=True)
    image_url = Column(String(500), nullable=True)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class MenuPlan(Base):
    """
    План недельного меню (ПН–ПТ) для 3 вариантов.
    variant: 1..3
    weekday: 0..4 (ПН..ПТ)
    slot: BREAKFAST/LUNCH/DINNER
    """
    __tablename__ = "menu_plan"

    id = Column(Integer, primary_key=True)
    variant = Column(Integer, nullable=False)
    weekday = Column(Integer, nullable=False)
    slot = Column(String(20), nullable=False)
    item_id = Column(Integer, ForeignKey("menu_items.id"), nullable=False)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    item = relationship("MenuItem")


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    customer_username = Column(String(64), nullable=False)
    customer_display = Column(String(120), nullable=True)

    status = Column(String(20), nullable=False, default="NEW")
    desired_time = Column(String(10), nullable=True)  # "HH:MM"

    total_price = Column(Float, nullable=False, default=0.0)

    # JSON строка: [{"item_id":..., "name":..., "qty":..., "price":...}, ...]
    items_json = Column(Text, nullable=False, default="[]")

    locker_cell = Column(String(10), nullable=True)  # A1..A10
    pickup_pin = Column(String(10), nullable=True)   # 4 цифры

    updated_by = Column(String(64), nullable=True)

class LockerCell(Base):
    __tablename__ = "locker_cells"

    id = Column(Integer, primary_key=True)
    code = Column(String(10), unique=True, nullable=False)  # A1..A10
    status = Column(String(20), nullable=False, default="FREE")  # FREE / OCCUPIED

    current_order_id = Column(Integer, ForeignKey("orders.id"), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    current_order = relationship("Order")


# ---------------------------
# DB init / seed
# ---------------------------

def init_db():
    Base.metadata.create_all(bind=engine)


def seed_data(db, hash_password_fn):
    """
    Идемпотентный seed:
    - пользователей добавляет, если их нет
    - блюда добавляет, если их нет по имени
    - меню-план заполняет, только если план пустой
    """

    # --- settings
    stt = db.query(CanteenSettings).filter(CanteenSettings.id == 1).first()
    if not stt:
        stt = CanteenSettings(
            id=1,
            is_open=True,
            open_time="08:00",
            breakfast_end="12:00",
            lunch_end="15:00",
            close_time="17:00",
        )
        db.add(stt)
        db.commit()

    # --- users
    def ensure_user(username: str, password: str, role: str, display_name: str | None = None, menu_variant: int = 1):
        u = db.query(User).filter(User.username == username).first()
        if not u:
            u = User(
                username=username,
                password_hash=hash_password_fn(password),
                role=role,
                display_name=display_name,
                menu_variant=int(menu_variant),
            )
            db.add(u)
            db.commit()
        else:
            # если вдруг menu_variant пустой (редко), восстановим
            if getattr(u, "menu_variant", None) is None:
                u.menu_variant = int(menu_variant)
                db.commit()
    # --- locker cells (A1..A10)
    existing = {c.code: c for c in db.query(LockerCell).all()}

    for i in range(1, 11):
        code = f"A{i}"
        if code not in existing:
            db.add(LockerCell(code=code, status="FREE"))

    db.commit()

    # Синхронизация статусов: по умолчанию всё FREE,
    # а те ячейки, где реально лежат заказы IN_LOCKER — делаем OCCUPIED
    cells = db.query(LockerCell).all()
    for c in cells:
        c.status = "FREE"
        c.current_order_id = None
        c.updated_at = datetime.utcnow()
    db.commit()

    active = (
        db.query(Order)
        .filter(Order.status == "IN_LOCKER", Order.locker_cell.isnot(None))
        .all()
    )
    for o in active:
        cell = db.query(LockerCell).filter(LockerCell.code == o.locker_cell).first()
        if cell:
            cell.status = "OCCUPIED"
            cell.current_order_id = o.id
            cell.updated_at = datetime.utcnow()
    db.commit()

    ensure_user("admin", "admin123", "admin", "Администратор", menu_variant=1)
    ensure_user("cook", "cook123", "cook", "Повар", menu_variant=1)
    ensure_user("user", "user123", "user", "Пользователь", menu_variant=1)

    # --- menu items (шаблонные блюда)
    def ensure_item(
        name: str,
        category: str,
        price: float,
        stock: int,
        description: str = "",
        kcal: int | None = None,
        protein: float | None = None,
        fat: float | None = None,
        carbs: float | None = None,
        image_url: str | None = None,
    ):
        it = db.query(MenuItem).filter(MenuItem.name == name).first()
        if not it:
            it = MenuItem(
                name=name,
                category=category,
                price=float(price),
                stock=int(stock),
                is_active=True,
                description=description or None,
                kcal=kcal,
                protein=protein,
                fat=fat,
                carbs=carbs,
                image_url=image_url,
            )
            db.add(it)
            db.commit()

    # Завтрак
    ensure_item("Каша овсяная", "каши", 300, 40, "Овсянка на молоке, тёплая и сытная.", 250, 8, 6, 38)
    ensure_item("Каша рисовая", "каши", 300, 40, "Рисовая каша на молоке.", 240, 6, 5, 42)
    ensure_item("Омлет", "мясо", 450, 30, "Омлет из яиц с лёгкой зеленью.", 280, 18, 20, 4)
    ensure_item("Сырники", "выпечка", 500, 25, "Творожные сырники со сметаной.", 320, 14, 12, 40)
    ensure_item("Блины", "выпечка", 450, 30, "Блины, можно с вареньем.", 290, 8, 9, 45)
    ensure_item("Запеканка творожная", "выпечка", 500, 20, "Творожная запеканка.", 310, 16, 10, 38)
    ensure_item("Яйцо варёное", "мясо", 200, 50, "1 шт.", 80, 7, 5, 1)
    ensure_item("Сэндвич с курицей", "выпечка", 650, 25, "Сэндвич с курицей и овощами.", 420, 22, 14, 50)
    ensure_item("Мюсли с йогуртом", "десерты", 550, 25, "Мюсли + йогурт.", 360, 12, 10, 55)

    # Обед (супы / второе / гарниры / салаты)
    ensure_item("Борщ", "супы", 600, 35, "Классический борщ.", 250, 10, 12, 22)
    ensure_item("Суп лапша", "супы", 550, 35, "Куриный суп с лапшой.", 220, 12, 8, 24)
    ensure_item("Суп гороховый", "супы", 550, 35, "Гороховый суп.", 240, 11, 9, 28)
    ensure_item("Шурпа", "супы", 650, 25, "Наваристый суп.", 280, 14, 14, 25)

    ensure_item("Плов", "мясо", 800, 35, "Плов с мясом.", 520, 18, 18, 70)
    ensure_item("Лагман", "мясо", 850, 25, "Лагман с мясом и овощами.", 560, 20, 16, 78)
    ensure_item("Котлета куриная", "мясо", 600, 40, "Куриная котлета.", 310, 20, 18, 10)
    ensure_item("Тефтели", "мясо", 650, 35, "Тефтели в соусе.", 340, 18, 20, 14)
    ensure_item("Куриное филе на гриле", "мясо", 750, 30, "Филе, приготовленное на гриле.", 330, 30, 10, 3)
    ensure_item("Рыба запечённая", "мясо", 780, 25, "Рыба запечённая с лимоном.", 310, 26, 12, 2)
    ensure_item("Пельмени", "мясо", 750, 25, "Пельмени отварные.", 540, 20, 20, 70)

    ensure_item("Пюре картофельное", "гарниры", 350, 60, "Картофельное пюре.", 210, 4, 8, 28)
    ensure_item("Гречка", "гарниры", 300, 60, "Гречневая крупа.", 190, 6, 3, 33)
    ensure_item("Рис", "гарниры", 300, 60, "Рис отварной.", 200, 4, 2, 42)
    ensure_item("Макароны", "гарниры", 300, 60, "Макароны отварные.", 230, 7, 2, 46)
    ensure_item("Овощи на пару", "гарниры", 350, 40, "Овощи на пару.", 120, 4, 2, 18)
    ensure_item("Рагу овощное", "гарниры", 450, 30, "Овощное рагу.", 180, 4, 6, 25)

    ensure_item("Салат витаминный", "салаты", 350, 45, "Капуста, морковь, зелень.", 120, 2, 5, 14)
    ensure_item("Салат греческий", "салаты", 450, 35, "Овощи + сыр.", 200, 6, 14, 10)
    ensure_item("Салат из огурцов", "салаты", 300, 40, "Огурцы + зелень.", 90, 2, 5, 6)

    # Напитки
    ensure_item("Чай чёрный", "напитки", 150, 200, "Чай чёрный, 200 мл.", 2)
    ensure_item("Чай зелёный", "напитки", 150, 200, "Чай зелёный, 200 мл.", 2)
    ensure_item("Компот", "напитки", 200, 200, "Компот, 200 мл.", 90)
    ensure_item("Какао", "напитки", 250, 120, "Какао, 200 мл.", 160, 6, 5, 22)
    ensure_item("Сок", "напитки", 250, 150, "Сок, 200 мл.", 110)
    ensure_item("Вода", "напитки", 150, 300, "Вода, 0.5 л.", 0)

    # Десерты
    ensure_item("Йогурт", "десерты", 350, 60, "Йогурт порционный.", 180, 6, 5, 28)
    ensure_item("Печенье", "десерты", 200, 100, "Печенье, 1 порция.", 220, 4, 9, 30)

    # --- меню-план (если план пустой — заполним)
    plan_count = db.query(MenuPlan).count()
    if plan_count > 0:
        return

    def item_id_by_name(name: str) -> int | None:
        it = db.query(MenuItem).filter(MenuItem.name == name).first()
        return int(it.id) if it else None

    def add_plan(variant: int, weekday: int, slot: str, names: list[str]):
        for n in names:
            iid = item_id_by_name(n)
            if iid:
                db.add(MenuPlan(variant=int(variant), weekday=int(weekday), slot=slot, item_id=int(iid)))

    # Базы для вариантов (будем слегка "крутить" по дням)
    v1_breakfast = ["Каша овсяная", "Омлет", "Сырники", "Блины", "Чай чёрный", "Компот"]
    v1_lunch = ["Борщ", "Плов", "Котлета куриная", "Пюре картофельное", "Салат витаминный", "Компот"]
    v1_dinner = ["Куриное филе на гриле", "Гречка", "Рагу овощное", "Салат греческий", "Чай зелёный", "Йогурт"]

    v2_breakfast = ["Каша рисовая", "Яйцо варёное", "Запеканка творожная", "Булочки", "Какао", "Сок"]
    # "Булочки" как отдельного блюда нет — заменим на "Сэндвич с курицей" для устойчивости
    v2_breakfast = ["Каша рисовая", "Яйцо варёное", "Запеканка творожная", "Сэндвич с курицей", "Какао", "Сок"]

    v2_lunch = ["Суп гороховый", "Тефтели", "Рис", "Макароны", "Салат из огурцов", "Компот"]
    v2_dinner = ["Пельмени", "Рыба запечённая", "Пюре картофельное", "Овощи на пару", "Чай чёрный", "Печенье"]

    v3_breakfast = ["Мюсли с йогуртом", "Сэндвич с курицей", "Блины", "Чай зелёный", "Вода", "Йогурт"]
    v3_lunch = ["Шурпа", "Лагман", "Куриное филе на гриле", "Гречка", "Салат витаминный", "Сок"]
    v3_dinner = ["Рыба запечённая", "Рагу овощное", "Овощи на пару", "Салат греческий", "Компот", "Йогурт"]

    def rotate(lst: list[str], shift: int) -> list[str]:
        if not lst:
            return lst
        s = shift % len(lst)
        return lst[s:] + lst[:s]

    for weekday in range(0, 5):
        # Variant 1
        add_plan(1, weekday, "BREAKFAST", rotate(v1_breakfast, weekday)[:5])
        add_plan(1, weekday, "LUNCH", rotate(v1_lunch, weekday)[:6])
        add_plan(1, weekday, "DINNER", rotate(v1_dinner, weekday)[:5])

        # Variant 2
        add_plan(2, weekday, "BREAKFAST", rotate(v2_breakfast, weekday)[:5])
        add_plan(2, weekday, "LUNCH", rotate(v2_lunch, weekday)[:6])
        add_plan(2, weekday, "DINNER", rotate(v2_dinner, weekday)[:5])

        # Variant 3
        add_plan(3, weekday, "BREAKFAST", rotate(v3_breakfast, weekday)[:5])
        add_plan(3, weekday, "LUNCH", rotate(v3_lunch, weekday)[:6])
        add_plan(3, weekday, "DINNER", rotate(v3_dinner, weekday)[:5])

    db.commit()
