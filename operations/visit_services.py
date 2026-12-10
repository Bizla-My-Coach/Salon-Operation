"""Simple visit flow: the optional catalogue services each staff member does.

Kept apart from the old SOP ``VisitService`` rows, which build step lists and
timers. These rows only say "this staff member did this service for this
person", so later stock tracking can use each service's product list.
"""
from .models import Service, VisitStaffService


def service_label(service):
    return ' · '.join(part for part in (service.name, service.category, service.code) if part)


def service_options():
    """Every active service, A to Z, for the picker on the assign and record pages."""
    services = sorted(Service.objects.filter(active=True), key=lambda s: (s.name.lower(), s.code))
    return [{'id': s.pk, 'label': service_label(s), 'name': s.name} for s in services]


def chips(rows):
    return [{'id': row.service_id, 'label': service_label(row.service), 'name': row.service.name} for row in rows]


def posted_chips(ids):
    found = {s.pk: s for s in Service.objects.filter(pk__in=ids)}
    return [{'id': pk, 'label': service_label(found[pk]), 'name': found[pk].name} for pk in ids if pk in found]


def clean_ids(values, allowed):
    """Posted service ids, in order, without repeats, only those in ``allowed``."""
    result = []
    for value in values:
        if str(value).isdigit() and int(value) in allowed and int(value) not in result:
            result.append(int(value))
    return result


def allowed_ids(visit):
    """Active services, plus any already on this visit (kept even if since switched off)."""
    return set(Service.objects.filter(active=True).values_list('pk', flat=True)) | set(
        visit.staff_services.values_list('service_id', flat=True))


def staff_services(visit):
    """{(customer_id, employee_id): [rows]} for a visit."""
    result = {}
    for row in visit.staff_services.select_related('service').order_by('id'):
        result.setdefault((row.customer_id, row.employee_id), []).append(row)
    return result


def set_services(visit, customer, employee, ids, by):
    """Make the services for one person and one staff member exactly ``ids``."""
    current = {row.service_id: row for row in VisitStaffService.objects.filter(
        visit=visit, customer=customer, employee=employee)}
    for service_id, row in current.items():
        if service_id not in ids:
            row.delete()
    for service_id in ids:
        if service_id not in current:
            VisitStaffService.objects.create(visit=visit, customer=customer, employee=employee,
                                             service_id=service_id, added_by=by)


def clear_services(visit, customer, employee=None):
    rows = VisitStaffService.objects.filter(visit=visit, customer=customer)
    if employee is not None:
        rows = rows.filter(employee=employee)
    rows.delete()
