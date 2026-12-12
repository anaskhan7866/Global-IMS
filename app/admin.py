"""
Admin panel (SQLAdmin) at /admin/. Uses the app's own sign-in: only active superusers
get in; anyone else is sent to /login/. The inventory ledger is read-only here.
"""

from decimal import Decimal

from markupsafe import Markup, escape
from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.core.database import SessionLocal, engine
from app.models import (
    Company, Contact, DailyCoreBoxDispatch, Employee, InventoryLedger, Item, ProductionLog,
    PurchaseOrder, User, format_quantity,
)
from app.core.security import SESSION_AUTH_HASH_KEY, SESSION_USER_KEY, hash_password, session_auth_hash


def _session_superuser_id(user_id, auth_hash) -> int | None:
    if not user_id:
        return None
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if user and user.is_active and user.is_superuser and auth_hash == session_auth_hash(user.password_hash):
            return user.id
    return None


class SharedSessionAuth(AuthenticationBackend):
    """Reuse the main app's session cookie instead of a second admin login."""

    def __init__(self):
        super().__init__(secret_key='unused')
        self.middlewares = []  # the outer app's SessionMiddleware already provides request.session

    async def login(self, request: Request):
        return RedirectResponse('/login/?next=/admin/', status_code=303)

    async def logout(self, request: Request):
        request.session.clear()
        return RedirectResponse('/login/', status_code=303)

    async def authenticate(self, request: Request):
        user_id = await run_in_threadpool(
            _session_superuser_id, request.session.get(SESSION_USER_KEY), request.session.get(SESSION_AUTH_HASH_KEY)
        )
        if user_id is None:
            return RedirectResponse('/login/?next=/admin/', status_code=303)
        return True


def _badge(text: str, bg: str, fg: str) -> Markup:
    return Markup(
        f'<span style="background-color:{bg};color:{fg};font-weight:600;padding:2px 8px;border-radius:9999px;">'
        f'{escape(text)}</span>'
    )


class ItemAdmin(ModelView, model=Item):
    name_plural = 'Items'
    icon = 'fa-solid fa-box'
    column_list = [Item.name, Item.type, Item.current_stock, Item.is_active, Item.updated_at]
    column_searchable_list = [Item.name]
    column_sortable_list = [Item.name, Item.type, Item.current_stock, Item.updated_at]
    column_default_sort = [(Item.name, False)]
    form_columns = [Item.name, Item.type, Item.current_stock, Item.is_active]
    form_choices = {'type': [('Finished Good', 'Finished Good'), ('Raw Material', 'Raw Material')]}
    column_labels = {Item.current_stock: 'Current stock'}
    column_formatters = {
        Item.type: lambda m, a: _badge(m.type, '#DBEAFE', '#1E40AF') if m.type == 'Raw Material'
        else _badge(m.type, '#D1FAE5', '#065F46'),
        Item.current_stock: lambda m, a: f"{format_quantity(m.current_stock, m.unit_of_measure)} {m.unit_label}",
    }


class EmployeeAdmin(ModelView, model=Employee):
    icon = 'fa-solid fa-user'
    column_list = [Employee.first_name, Employee.last_name, Employee.is_active, Employee.created_at]
    column_searchable_list = [Employee.first_name, Employee.last_name]
    column_sortable_list = [Employee.last_name, Employee.first_name, Employee.created_at]
    form_columns = [Employee.first_name, Employee.last_name, Employee.is_active]


class ProductionLogAdmin(ModelView, model=ProductionLog):
    icon = 'fa-solid fa-clipboard-list'
    column_list = [ProductionLog.production_date, ProductionLog.employee, ProductionLog.item, ProductionLog.quantity]
    column_sortable_list = [ProductionLog.production_date, ProductionLog.quantity]
    column_default_sort = [(ProductionLog.production_date, True)]
    form_columns = [ProductionLog.employee, ProductionLog.item, ProductionLog.quantity, ProductionLog.production_date]


class CompanyAdmin(ModelView, model=Company):
    name_plural = 'Companies'
    icon = 'fa-solid fa-building'
    column_list = [Company.name, Company.is_active, Company.created_at]
    column_searchable_list = [Company.name]
    column_sortable_list = [Company.name, Company.created_at]
    form_columns = [Company.name, Company.is_active]


class DispatchAdmin(ModelView, model=DailyCoreBoxDispatch):
    name = 'Daily Core Box Dispatch'
    name_plural = 'Daily Core Box Dispatches'
    icon = 'fa-solid fa-truck'
    column_list = [DailyCoreBoxDispatch.dispatch_date, DailyCoreBoxDispatch.company, DailyCoreBoxDispatch.box_type,
                   DailyCoreBoxDispatch.quantity, DailyCoreBoxDispatch.gate_pass_number,
                   DailyCoreBoxDispatch.vehicle_number, DailyCoreBoxDispatch.location_to,
                   DailyCoreBoxDispatch.attachment_name]
    column_labels = {DailyCoreBoxDispatch.attachment_name: 'Image'}
    column_formatters = {
        DailyCoreBoxDispatch.attachment_name: lambda m, a: Markup(
            f'<a href="/daily-core-box/entry/{int(m.id)}/image/" target="_blank" rel="noopener">View image</a>'
        ) if m.has_attachment else '-',
    }
    column_searchable_list = [DailyCoreBoxDispatch.box_type, DailyCoreBoxDispatch.gate_pass_number,
                              DailyCoreBoxDispatch.vehicle_number, DailyCoreBoxDispatch.location_to]
    column_sortable_list = [DailyCoreBoxDispatch.dispatch_date, DailyCoreBoxDispatch.quantity]
    column_default_sort = [(DailyCoreBoxDispatch.dispatch_date, True)]
    form_columns = [DailyCoreBoxDispatch.company, DailyCoreBoxDispatch.box_type, DailyCoreBoxDispatch.quantity,
                    DailyCoreBoxDispatch.dispatch_date, DailyCoreBoxDispatch.gate_pass_number,
                    DailyCoreBoxDispatch.vehicle_number, DailyCoreBoxDispatch.location_to]
    column_details_exclude_list = [DailyCoreBoxDispatch.attachment_data]


class ContactAdmin(ModelView, model=Contact):
    icon = 'fa-solid fa-address-book'
    column_list = [Contact.company_name, Contact.type, Contact.contact_person, Contact.email, Contact.phone,
                   Contact.GST_number, Contact.is_active]
    column_searchable_list = [Contact.company_name, Contact.contact_person, Contact.email, Contact.phone, Contact.GST_number]
    column_sortable_list = [Contact.company_name, Contact.type]
    column_default_sort = [(Contact.company_name, False)]
    form_columns = [Contact.type, Contact.company_name, Contact.contact_person, Contact.is_active, Contact.email,
                    Contact.phone, Contact.GST_number, Contact.address]
    form_choices = {'type': [('Vendor', 'Vendor'), ('Client', 'Client')]}
    column_formatters = {
        Contact.type: lambda m, a: _badge(m.type, '#FFEDD5', '#7C2D12') if m.type == 'Vendor'
        else _badge(m.type, '#DBEAFE', '#1E3A8A'),
    }


def _money(value) -> str:
    return f"{Decimal(value or 0):,.2f}"


class LedgerAdmin(ModelView, model=InventoryLedger):
    """Append-only: entries can be viewed but never edited or deleted."""
    name = 'Inventory Ledger Entry'
    name_plural = 'Inventory Ledger'
    icon = 'fa-solid fa-book'
    can_create = False
    can_edit = False
    can_delete = False
    column_list = [InventoryLedger.timestamp, InventoryLedger.transaction_type, InventoryLedger.item,
                   InventoryLedger.quantity_changed, InventoryLedger.unit_cost, InventoryLedger.selling_price,
                   InventoryLedger.total_cost, InventoryLedger.contact, InventoryLedger.generic_reference_id]
    column_searchable_list = [InventoryLedger.generic_reference_id, InventoryLedger.narration]
    column_sortable_list = [InventoryLedger.timestamp, InventoryLedger.transaction_type, InventoryLedger.quantity_changed]
    column_default_sort = [(InventoryLedger.timestamp, True)]
    column_formatters = {
        InventoryLedger.transaction_type: lambda m, a: _badge(
            m.transaction_type,
            *{'In': ('#D1FAE5', '#065F46'), 'Out': ('#FEE2E2', '#991B1B'),
              'Manufactured': ('#EDE9FE', '#5B21B6')}.get(m.transaction_type, ('#F3F4F6', '#1F2937')),
        ),
        InventoryLedger.quantity_changed: lambda m, a: Markup(
            f'<span style="color:{"#059669" if m.quantity_changed > 0 else "#DC2626"};font-weight:700;">'
            f'{"+" if m.quantity_changed > 0 else ""}{Decimal(m.quantity_changed):,.2f}</span>'
        ),
        InventoryLedger.unit_cost: lambda m, a: _money(m.unit_cost),
        InventoryLedger.selling_price: lambda m, a: _money(m.selling_price) if m.selling_price and m.selling_price > 0 else '-',
        InventoryLedger.total_cost: lambda m, a: _money(m.total_cost),
    }


class PurchaseOrderAdmin(ModelView, model=PurchaseOrder):
    icon = 'fa-solid fa-file-invoice'
    column_list = [PurchaseOrder.id, PurchaseOrder.vendor, PurchaseOrder.location, PurchaseOrder.item,
                   PurchaseOrder.quantity, PurchaseOrder.order_date, PurchaseOrder.expected_delivery_date,
                   PurchaseOrder.status]
    column_searchable_list = [PurchaseOrder.location]
    column_sortable_list = [PurchaseOrder.id, PurchaseOrder.order_date, PurchaseOrder.expected_delivery_date]
    column_default_sort = [(PurchaseOrder.order_date, True)]
    form_columns = [PurchaseOrder.vendor, PurchaseOrder.item, PurchaseOrder.quantity, PurchaseOrder.order_date,
                    PurchaseOrder.location, PurchaseOrder.expected_delivery_date, PurchaseOrder.status]
    form_choices = {'status': [('Pending', 'Pending'), ('Delivered', 'Delivered')]}
    column_formatters = {
        PurchaseOrder.status: lambda m, a: _badge(m.status, '#D1FAE5', '#065F46') if m.status == 'Delivered'
        else _badge(m.status, '#FEF3C7', '#92400E'),
    }


class UserAdmin(ModelView, model=User):
    """Accounts. Type a new password in 'New password' to set or change it."""
    icon = 'fa-solid fa-key'
    column_list = [User.username, User.is_active, User.is_superuser, User.last_login, User.created_at]
    column_searchable_list = [User.username]
    column_sortable_list = [User.username, User.created_at, User.last_login]
    form_columns = [User.username, User.is_active, User.is_superuser]
    column_details_exclude_list = [User.password_hash]

    async def scaffold_form(self, rules=None):
        from wtforms import PasswordField
        from wtforms.validators import Length, Optional

        form_class = await super().scaffold_form(rules)
        form_class.new_password = PasswordField(
            'New password', validators=[Optional(), Length(min=10, message="Use at least 10 characters.")],
            description="Leave blank to keep the current password.",
        )
        return form_class

    async def on_model_change(self, data, model, is_created, request):
        new_password = data.pop('new_password', None)
        if new_password:
            model.password_hash = hash_password(new_password)
        elif is_created:
            raise ValueError("A new user needs a password.")


def setup_admin(app) -> Admin:
    admin = Admin(app, engine, session_maker=SessionLocal, authentication_backend=SharedSessionAuth(),
                  title='Global-IMS Admin', base_url='/admin')
    for view in (ItemAdmin, EmployeeAdmin, ProductionLogAdmin, CompanyAdmin, DispatchAdmin, ContactAdmin,
                 LedgerAdmin, PurchaseOrderAdmin, UserAdmin):
        admin.add_view(view)
    return admin
