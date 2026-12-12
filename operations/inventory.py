"""Branch stock: products in, products used by services, counts and low stock alerts.

Quantities are always in the product's base unit (g, ml, pcs ...). A service's
product list comes from the app (``ServiceProduct``) once an admin has edited
it, otherwise from the SOP workbook's task inventory.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import F, Q, Sum
from django.db.models.functions import Coalesce

from .models import (
    BranchStock, InventoryItem, ServiceProduct, StockMovement, TaskInventory, VisitAssignment, VisitStaffService,
)

ZERO = Decimal('0')
UNITS = ['g', 'ml', 'pcs', 'kg', 'litre', 'sheet', 'pair', 'tube', 'bottle']


def parse_quantity(value):
    """A positive or zero decimal from a form, or None."""
    try:
        number = Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or number < 0 or number > Decimal('99999999'):
        return None
    return number.quantize(Decimal('0.001'))


def show(number):
    """12.500 -> '12.5', 3.000 -> '3'."""
    if number is None:
        return ''
    text = f'{Decimal(number):f}'
    return text.rstrip('0').rstrip('.') if '.' in text else text


def next_code():
    used = set(InventoryItem.objects.filter(code__startswith='PRD').values_list('code', flat=True))
    number = len(used) + 1
    while f'PRD{number:04d}' in used:
        number += 1
    return f'PRD{number:04d}'


def sop_products(service):
    """{item: quantity} from the SOP workbook's task inventory for one service."""
    totals = defaultdict(lambda: ZERO)
    rows = TaskInventory.objects.filter(service=service, active=True, inventory__active=True).select_related('inventory')
    for row in rows:
        totals[row.inventory] += row.effective_quantity or row.standard_quantity or ZERO
    return {item: qty for item, qty in totals.items() if qty > 0}


def service_products(service):
    """{item: quantity per service} used for stock deduction."""
    if service.products_customised:
        return {row.item: row.quantity for row in
                ServiceProduct.objects.filter(service=service, item__active=True).select_related('item') if row.quantity > 0}
    return sop_products(service)


def save_service_products(service, lines):
    """Replace a service's product list with ``lines`` ({item_id: quantity})."""
    with transaction.atomic():
        ServiceProduct.objects.filter(service=service).exclude(item_id__in=lines).delete()
        for item_id, quantity in lines.items():
            ServiceProduct.objects.update_or_create(service=service, item_id=item_id, defaults={'quantity': quantity})
        if not service.products_customised:
            service.products_customised = True
            service.save(update_fields=['products_customised', 'updated_at'])


def reset_service_products(service):
    with transaction.atomic():
        ServiceProduct.objects.filter(service=service).delete()
        service.products_customised = False
        service.save(update_fields=['products_customised', 'updated_at'])


def move(branch, item, quantity, kind, by=None, **links):
    """Change a branch's stock by ``quantity`` (signed) and record why. Call inside a transaction."""
    stock, _ = BranchStock.objects.select_for_update().get_or_create(branch=branch, item=item)
    stock.quantity = (stock.quantity or ZERO) + quantity
    stock.save(update_fields=['quantity', 'updated_at'])
    return StockMovement.objects.create(branch=branch, item=item, kind=kind, quantity=quantity,
                                        balance_after=stock.quantity, created_by=by, **links)


def stock_in(branch, item, quantity, by, note=''):
    with transaction.atomic():
        return move(branch, item, quantity, 'IN', by, note=note[:250])


def count_stock(branch, counts, by, note=''):
    """Set counted quantities ({item: counted}); records the difference. Returns changed rows."""
    changed = []
    with transaction.atomic():
        for item, counted in counts.items():
            stock, _ = BranchStock.objects.select_for_update().get_or_create(branch=branch, item=item)
            difference = counted - stock.quantity
            if difference:
                changed.append(move(branch, item, difference, 'COUNT', by, note=note[:250]))
    return changed


def reconcile_visit(visit, by=None):
    """Make the visit's stock usage match its saved services.

    A service counts once the staff member has saved their card for that person.
    Removing it (or its staff card) gives the products back. Only branches that
    track inventory are changed, and only from the moment tracking is on.
    """
    branch = visit.branch
    if not branch.track_inventory:
        return
    with transaction.atomic():
        done = set(VisitAssignment.objects.filter(visit=visit, status='DONE').values_list('customer_id', 'employee_id'))
        main = visit.customer_id
        done = {(cid or main, eid) for cid, eid in done}
        wanted = {}
        for row in VisitStaffService.objects.filter(visit=visit).select_related('service'):
            if (row.customer_id, row.employee_id) in done:
                wanted[(row.customer_id, row.employee_id, row.service_id)] = row.service
        applied = defaultdict(lambda: defaultdict(lambda: ZERO))
        for move_row in StockMovement.objects.filter(visit=visit, kind__in=['USE', 'RETURN']):
            key = (move_row.customer_id, move_row.employee_id, move_row.service_id)
            applied[key][move_row.item_id] += move_row.quantity
        for key, service in wanted.items():
            if any(qty for qty in applied.get(key, {}).values()):
                continue
            customer_id, employee_id, _ = key
            for item, quantity in service_products(service).items():
                move(branch, item, -quantity, 'USE', by, visit=visit, customer_id=customer_id,
                     employee_id=employee_id, service=service)
        for key, items in applied.items():
            if key in wanted:
                continue
            customer_id, employee_id, service_id = key
            for item_id, net in items.items():
                if net:
                    move(branch, InventoryItem.objects.get(pk=item_id), -net, 'RETURN', by, visit=visit,
                         customer_id=customer_id, employee_id=employee_id, service_id=service_id)


def alert_q():
    """Stock rows at or under their alert level, or out."""
    level = Coalesce(F('low_level'), F('item__low_stock_level'))
    return Q(quantity__lte=0) | Q(quantity__lte=level)


def low_stock(branches):
    return (BranchStock.objects.filter(branch__in=branches, item__active=True).filter(alert_q())
            .select_related('item', 'branch').order_by('quantity', 'item__name'))


def used_since(branch, start):
    """{item_id: quantity used} since ``start`` (positive numbers)."""
    rows = (StockMovement.objects.filter(branch=branch, kind__in=['USE', 'RETURN'], created_at__gte=start)
            .values('item_id').annotate(total=Sum('quantity')))
    return {row['item_id']: -row['total'] for row in rows if row['total']}
