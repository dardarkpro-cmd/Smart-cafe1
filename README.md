# Умная столовая MVP (Streamlit)

## Быстрый запуск локально
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
streamlit run app.py
Роли и тестовые аккаунты
 • admin / admin123
 • cook / cook123
 • user / user123
 Что Делают
 • Пользователь: меню → корзина → заказ → отслеживание статуса
 • Повар: принять → READY → в постамат → выдача
 • Админ: график работы, меню-план, управление пользователями