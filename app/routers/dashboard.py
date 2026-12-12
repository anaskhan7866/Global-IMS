"""Finance page: current-month revenue, COGS, gross profit, stock value and a 6-month trend."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db, localdate
from app.services.dashboard import get_financial_metrics, get_monthly_trend
from app.web import current_user, render

router = APIRouter(dependencies=[Depends(current_user)])


@router.get('/dashboard/', name='dashboard:home')
def dashboard_home(request: Request, db: Session = Depends(get_db)):
    today = localdate()
    metrics = get_financial_metrics(db, start_date=today.replace(day=1), end_date=today)
    return render(request, 'dashboard/home.html', {
        'financial_metrics': metrics,
        'total_revenue': metrics['total_revenue'],
        'total_cogs': metrics['total_cogs'],
        'gross_profit': metrics['gross_profit'],
        'total_inventory_value': metrics['total_inventory_value'],
        'sales_trend': get_monthly_trend(db, months=6, today=today),
        'current_month_name': today.strftime('%B %Y'),
        'today': today,
    })
