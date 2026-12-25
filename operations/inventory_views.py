"""Inventory screens: branch stock, stock in, stock count, history, products,
service product lists and which branches track stock.

Managers work on their own branch; admins and general managers pick a branch.
Only admins and general managers edit products and service product lists.
"""
from datetime import datetime, time, timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .decorators import roles_required
from .forms import BootstrapMixin
from .inventory import (
    UNITS, alert_q, count_stock, low_stock, next_code, parse_quantity, reset_service_products,
    save_service_products, service_products, show, sop_products, stock_in, used_since,
)
from .models import Branch, BranchStock, InventoryItem, Service, ServiceProduct, StockMovement
from .roster import working_branch

STAFF_ROLES = ('ADMIN', 'GENERAL_MANAGER', 'MANAGER')
EDIT_ROLES = ('ADMIN', 'GENERAL_MANAGER')
USAGE_DAYS = 30


def _see_all(user):
    return user.is_superuser or user.profile.role in EDIT_ROLES


def _branch(request):
    """The branch this request may work on, or None."""
    if not _see_all(request.user):
        return working_branch(request.user) or request.user.profile.branch
    value = request.POST.get('branch') or request.GET.get('branch')
    branches = Branch.objects.filter(active=True).order_by('name', 'pk')
    if value and str(value).isdigit():
        return branches.filter(pk=value).first()
    return branches.filter(track_inventory=True).first() or branches.first()


def _url(name, branch, request, **extra):
    query = {**extra}
    if _see_all(request.user) and branch:
        query['branch'] = branch.pk
    url = reverse(name)
    if query:
        url += '?' + '&'.join(f'{k}={v}' for k, v in query.items() if v not in (None, ''))
    return url


def _since(days):
    first = timezone.localdate() - timedelta(days=days - 1)
    return timezone.make_aware(datetime.combine(first, time.min))


def _base(request, branch, tab):
    see_all = _see_all(request.user)
    tabs = [('inventory_stock', 'Stock'), ('inventory_count', 'Stock count'), ('inventory_history', 'History')]
    if see_all:
        tabs += [('inventory_products', 'Products'), ('inventory_service_products', 'Service products'),
                 ('inventory_branches', 'Branches')]
    branch_tabs = {'inventory_stock', 'inventory_count', 'inventory_history'}
    return {
        'branch': branch, 'see_all': see_all, 'tab': tab,
        'tabs': [{'name': name, 'label': label, 'current': name == tab,
                  'url': _url(name, branch, request) if name in branch_tabs else reverse(name)} for name, label in tabs],
        'branches': Branch.objects.filter(active=True).order_by('name') if see_all else [],
        'branch_picker': tab in branch_tabs and see_all,
    }


def _item_choices():
    return InventoryItem.objects.filter(active=True).order_by('name', 'code')


def _label(item):
    unit = f' ({item.base_unit})' if item.base_unit else ''
    return f'{item.name}{unit}'


@roles_required(*STAFF_ROLES)
def inventory_stock(request):
    branch = _branch(request)
    context = _base(request, branch, 'inventory_stock')
    if branch is None:
        return render(request, 'operations/inventory_stock.html', {**context, 'no_branch': True})
    show_filter = request.GET.get('show', '')
    rows = list(BranchStock.objects.filter(branch=branch, item__active=True).select_related('item').order_by('item__name'))
    used = used_since(branch, _since(USAGE_DAYS))
    for row in rows:
        row.used = used.get(row.item_id, Decimal('0'))
        days_left = int(row.quantity / (row.used / USAGE_DAYS)) if row.used > 0 and row.quantity > 0 else None
        # Only worth showing when it is soon enough to act on.
        row.days_left = days_left if days_left is not None and days_left <= 60 else None
    counts = {'all': len(rows), 'LOW': sum(r.state == 'LOW' for r in rows), 'OUT': sum(r.state == 'OUT' for r in rows)}
    if show_filter in ('LOW', 'OUT'):
        rows = [r for r in rows if r.state == show_filter]
    elif show_filter == 'ALERT':
        rows = [r for r in rows if r.state != 'OK']
    items = list(_item_choices())
    return render(request, 'operations/inventory_stock.html', {
        **context, 'rows': rows, 'counts': counts, 'show': show_filter,
        'items': [{'pk': i.pk, 'label': _label(i), 'unit': i.base_unit or 'units',
                   'pack': show(i.purchase_pack_quantity) if i.purchase_pack_quantity else '',
                   'pack_unit': i.purchase_pack_unit or 'pack'} for i in items],
        'filters': [('', 'All', counts['all']), ('ALERT', 'Needs attention', counts['LOW'] + counts['OUT']),
                    ('LOW', 'Low', counts['LOW']), ('OUT', 'Out', counts['OUT'])],
        'filter_url': _url('inventory_stock', branch, request),
        'usage_days': USAGE_DAYS,
    })


@roles_required(*STAFF_ROLES)
@require_POST
def inventory_stock_in(request):
    branch = _branch(request)
    if branch is None:
        messages.error(request, 'No branch linked to your account.')
        return redirect('inventory_stock')
    back = _url('inventory_stock', branch, request)
    item = InventoryItem.objects.filter(pk=request.POST.get('item') or 0, active=True).first()
    amount = parse_quantity(request.POST.get('amount', ''))
    if item is None:
        messages.error(request, 'Choose the product that came in.')
        return redirect(back)
    if not amount:
        messages.error(request, 'Enter how much came in (more than 0).')
        return redirect(back)
    quantity = amount
    if request.POST.get('unit') == 'pack':
        if not item.purchase_pack_quantity:
            messages.error(request, f'{item.name} has no pack size yet. Enter the amount in {item.base_unit or "units"}.')
            return redirect(back)
        quantity = amount * item.purchase_pack_quantity
    movement = stock_in(branch, item, quantity, request.user, request.POST.get('note', '').strip())
    unit = item.base_unit or 'units'
    messages.success(request, f'Added {show(quantity)} {unit} of {item.name}. {branch.name} now has '
                              f'{show(movement.balance_after)} {unit}.')
    return redirect(back)


@roles_required(*STAFF_ROLES)
@require_http_methods(['GET', 'POST'])
def inventory_count(request):
    branch = _branch(request)
    context = _base(request, branch, 'inventory_count')
    if branch is None:
        return render(request, 'operations/inventory_count.html', {**context, 'no_branch': True})
    show_all = request.GET.get('all') == '1' or request.POST.get('all') == '1'
    stock = {row.item_id: row for row in BranchStock.objects.filter(branch=branch).select_related('item')}
    items = [i for i in _item_choices() if show_all or i.pk in stock]
    errors = []
    if request.method == 'POST':
        counts, levels = {}, {}
        for item in items:
            raw = request.POST.get(f'count_{item.pk}', '').strip()
            if raw:
                value = parse_quantity(raw)
                if value is None:
                    errors.append(f'{item.name}: enter a number of 0 or more.')
                else:
                    counts[item] = value
            raw_level = request.POST.get(f'level_{item.pk}', '').strip()
            current = stock.get(item.pk)
            current_level = current.low_level if current else None
            if raw_level == '':
                new_level = None
            else:
                new_level = parse_quantity(raw_level)
                if new_level is None:
                    errors.append(f'{item.name}: the alert level must be a number of 0 or more.')
                    continue
            if new_level != current_level:
                levels[item] = new_level
        if not errors:
            note = request.POST.get('note', '').strip()
            changed = count_stock(branch, counts, request.user, note)
            for item, level in levels.items():
                row, _ = BranchStock.objects.get_or_create(branch=branch, item=item)
                row.low_level = level
                row.save(update_fields=['low_level', 'updated_at'])
            if changed or levels:
                messages.success(request, f'Saved. {len(changed)} product{"s" if len(changed) != 1 else ""} corrected'
                                          f'{", alert levels updated" if levels else ""}.')
            else:
                messages.info(request, 'Nothing changed. Every count matched.')
            return redirect(_url('inventory_count', branch, request, all='1' if show_all else ''))
    rows = []
    for item in items:
        row = stock.get(item.pk)
        rows.append({
            'item': item, 'on_hand': show(row.quantity) if row else '0', 'unit': item.base_unit or 'units',
            'level': show(row.low_level) if row and row.low_level is not None else '',
            'default_level': show(item.low_stock_level),
            'count': request.POST.get(f'count_{item.pk}', '') if request.method == 'POST' else '',
        })
    return render(request, 'operations/inventory_count.html', {
        **context, 'rows': rows, 'errors': errors, 'show_all': show_all,
        'all_url': _url('inventory_count', branch, request, all='1'),
        'stocked_url': _url('inventory_count', branch, request),
    })


@roles_required(*STAFF_ROLES)
def inventory_history(request):
    branch = _branch(request)
    context = _base(request, branch, 'inventory_history')
    if branch is None:
        return render(request, 'operations/inventory_history.html', {**context, 'no_branch': True})
    days = request.GET.get('days', '7')
    days = int(days) if days in ('1', '7', '30', '90') else 7
    kind = request.GET.get('kind', '')
    start = _since(days)
    moves = (StockMovement.objects.filter(branch=branch, created_at__gte=start)
             .select_related('item', 'service', 'employee', 'created_by', 'customer'))
    if kind in dict(StockMovement.KINDS):
        moves = moves.filter(kind=kind)
    item_id = request.GET.get('item', '')
    if item_id.isdigit():
        moves = moves.filter(item_id=item_id)
    used = (StockMovement.objects.filter(branch=branch, kind__in=['USE', 'RETURN'], created_at__gte=start))
    by_product = [{'name': r['item__name'], 'unit': r['item__base_unit'], 'total': show(-r['total'])}
                  for r in used.values('item__name', 'item__base_unit').annotate(total=Sum('quantity')).order_by('total')
                  if r['total']]
    by_service = [{'name': r['service__name'], 'count': r['visits']} for r in
                  used.filter(kind='USE').exclude(service=None).values('service__name')
                  .annotate(visits=Count('visit', distinct=True)).order_by('-visits', 'service__name')[:10]]
    by_staff = [{'name': f"{r['employee__first_name']} {r['employee__last_name']}".strip() or r['employee__username'],
                 'count': r['visits']} for r in
                used.filter(kind='USE').exclude(employee=None)
                .values('employee__first_name', 'employee__last_name', 'employee__username')
                .annotate(visits=Count('visit', distinct=True)).order_by('-visits')[:10]]
    return render(request, 'operations/inventory_history.html', {
        **context, 'moves': list(moves[:300]), 'days': days, 'kind': kind, 'item_id': item_id,
        'kinds': StockMovement.KINDS, 'items': _item_choices(),
        'by_product': by_product, 'by_service': by_service, 'by_staff': by_staff,
        'day_choices': [(1, 'Today'), (7, '7 days'), (30, '30 days'), (90, '90 days')],
    })


class ProductForm(BootstrapMixin, forms.ModelForm):
    base_unit = forms.CharField(max_length=30, label='Unit', help_text='What you measure it in, e.g. g, ml or pcs.',
                                widget=forms.TextInput(attrs={'list': 'unit-list'}))
    purchase_pack_quantity = forms.DecimalField(required=False, min_value=0, max_digits=12, decimal_places=3,
                                                label='Pack size', help_text='How many units come in one pack, e.g. 500.')
    purchase_pack_unit = forms.CharField(required=False, max_length=30, label='Pack name',
                                         help_text='e.g. bottle, tube, box.')
    low_stock_level = forms.DecimalField(min_value=0, max_digits=12, decimal_places=3, initial=0,
                                         label='Low stock alert at',
                                         help_text='Warn when a branch has this many units or fewer. 0 = only when it runs out.')

    class Meta:
        model = InventoryItem
        fields = ['name', 'category', 'base_unit', 'purchase_pack_quantity', 'purchase_pack_unit', 'low_stock_level', 'active']
        labels = {'name': 'Product name', 'category': 'Category', 'active': 'In use'}

    def clean_name(self):
        name = ' '.join(self.cleaned_data['name'].split())
        clash = InventoryItem.objects.filter(name__iexact=name)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError('A product with this name already exists.')
        return name


@roles_required(*EDIT_ROLES)
@require_http_methods(['GET', 'POST'])
def inventory_products(request):
    context = _base(request, None, 'inventory_products')
    editing = None
    edit_id = request.POST.get('edit') or request.GET.get('edit')
    if edit_id and str(edit_id).isdigit():
        editing = get_object_or_404(InventoryItem, pk=edit_id)
    form = ProductForm(request.POST or None, instance=editing)
    if request.method == 'POST' and form.is_valid():
        item = form.save(commit=False)
        if not item.code:
            item.code = next_code()
        item.save()
        messages.success(request, f'{item.name} {"updated" if editing else "added"}.')
        return redirect('inventory_products')
    query = request.GET.get('q', '').strip()
    items = InventoryItem.objects.annotate(
        app_services=Count('service_products', distinct=True),
        sop_services=Count('taskinventory__service', filter=Q(taskinventory__active=True), distinct=True),
        branches_low=Count('branch_stock', filter=alert_q_prefixed(), distinct=True),
    ).order_by('-active', 'name')
    if query:
        items = items.filter(Q(name__icontains=query) | Q(category__icontains=query) | Q(code__icontains=query))
    return render(request, 'operations/inventory_products.html', {
        **context, 'form': form, 'editing': editing, 'items': items, 'q': query, 'units': UNITS,
        'total': InventoryItem.objects.count(),
    })


def alert_q_prefixed():
    from django.db.models import F
    from django.db.models.functions import Coalesce
    return (Q(branch_stock__quantity__lte=0) |
            Q(branch_stock__quantity__lte=Coalesce(F('branch_stock__low_level'), F('low_stock_level'))))


@roles_required(*EDIT_ROLES)
@require_http_methods(['GET', 'POST'])
def inventory_service_products(request):
    context = _base(request, None, 'inventory_service_products')
    services = Service.objects.filter(active=True).order_by('name', 'code')
    service = None
    chosen = request.POST.get('service') or request.GET.get('service')
    if chosen and str(chosen).isdigit():
        service = get_object_or_404(Service, pk=chosen)
    items = list(_item_choices())
    errors = []
    if request.method == 'POST' and service is not None:
        back = f"{reverse('inventory_service_products')}?service={service.pk}"
        if request.POST.get('action') == 'reset':
            reset_service_products(service)
            messages.success(request, f'{service.name} now uses the SOP workbook product list again.')
            return redirect(back)
        lines = {}
        valid = {i.pk for i in items} | set(ServiceProduct.objects.filter(service=service).values_list('item_id', flat=True))
        for item_id, raw in zip(request.POST.getlist('item'), request.POST.getlist('quantity')):
            if not item_id and not raw.strip():
                continue
            if not item_id.isdigit() or int(item_id) not in valid:
                errors.append('Choose a product on every line that has an amount.')
                continue
            quantity = parse_quantity(raw)
            if not quantity:
                errors.append('Enter an amount of more than 0 on every line that has a product.')
                continue
            if int(item_id) in lines:
                errors.append('A product is listed twice. Put the total on one line.')
                continue
            lines[int(item_id)] = quantity
        if not errors:
            save_service_products(service, lines)
            messages.success(request, f'Saved {len(lines)} product{"s" if len(lines) != 1 else ""} for {service.name}.')
            return redirect(back)
    rows, source = [], ''
    if service is not None:
        if request.method == 'POST':
            rows = [{'item': int(i) if i.isdigit() else None, 'quantity': q}
                    for i, q in zip(request.POST.getlist('item'), request.POST.getlist('quantity')) if i or q.strip()]
        else:
            current = service_products(service) if service.products_customised else sop_products(service)
            rows = [{'item': item.pk, 'quantity': show(qty)} for item, qty in sorted(current.items(), key=lambda kv: kv[0].name)]
        source = 'app' if service.products_customised else ('sop' if sop_products(service) else 'none')
        rows += [{'item': None, 'quantity': ''} for _ in range(3)]
    customised = Service.objects.filter(active=True, products_customised=True).count()
    with_sop = Service.objects.filter(active=True, products_customised=False,
                                      task_inventory__active=True).distinct().count()
    return render(request, 'operations/inventory_service_products.html', {
        **context, 'services': services, 'service': service, 'rows': rows, 'source': source, 'errors': errors,
        'items': [{'pk': i.pk, 'label': _label(i)} for i in items],
        'summary': {'total': services.count(), 'app': customised, 'sop': with_sop,
                    'none': services.count() - customised - with_sop},
    })


@roles_required(*EDIT_ROLES)
@require_http_methods(['GET', 'POST'])
def inventory_branches(request):
    context = _base(request, None, 'inventory_branches')
    branches = Branch.objects.filter(active=True).order_by('name')
    if request.method == 'POST':
        on = {int(v) for v in request.POST.getlist('track') if v.isdigit()}
        changed = 0
        for branch in branches:
            want = branch.pk in on
            if branch.track_inventory != want:
                branch.track_inventory = want
                branch.save(update_fields=['track_inventory'])
                changed += 1
        messages.success(request, f'Saved. {len(on)} branch{"es" if len(on) != 1 else ""} track stock.'
                         if changed else 'Nothing changed.')
        return redirect('inventory_branches')
    low = {row['branch_id']: row['n'] for row in low_stock(branches).values('branch_id').annotate(n=Count('pk'))}
    rows = [{'branch': b, 'low': low.get(b.pk, 0),
             'products': BranchStock.objects.filter(branch=b).count()} for b in branches]
    return render(request, 'operations/inventory_branches.html', {**context, 'rows': rows})
