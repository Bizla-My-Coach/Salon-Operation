from .roster import working_branch
from .review_workflow import is_review_admin
from .customer_types import simple_flow_enabled


def acting_branch(request):
    user = request.user
    profile = getattr(user, "profile", None) if user.is_authenticated else None
    context = {'review_admin': bool(user.is_authenticated and is_review_admin(user)),
        'can_manage_records': bool(user.is_authenticated and user.is_staff and (
        user.is_superuser or user.has_module_perms('operations')
    )), 'acting_branch': None, 'simple_flow': simple_flow_enabled()}
    if profile and profile.role == "GENERAL_MANAGER":
        context['acting_branch'] = working_branch(user)
    context['low_stock_count'] = _low_stock_count(user, profile)
    match = getattr(request, 'resolver_match', None)
    view = match.url_name if match else ''
    fast = {
        'dashboard', 'manager_dashboard', 'manager_summary', 'general_manager_overview', 'general_manager_dashboard', 'admin_dashboard',
        'employee_dashboard', 'execute_service', 'admin_visits', 'visit_detail',
        'manager_staff', 'general_manager_staff', 'admin_staff',
        'review_inbox', 'review_detail', 'google_review_inbox', 'google_review_detail',
    }
    full = fast | {
        'admin_reports', 'branch_reports', 'service_catalog', 'review_reports', 'google_review_analytics',
        'google_review_assignments', 'import_data',
    }
    partial = {
        'branch_roster', 'my_profile', 'assign_staff', 'change_password', 'new_visit', 'edit_visit_services',
        'verify_service', 'verify_visit', 'add_invoice', 'cancel_and_reassign_service',
        'create_user', 'staff_password_reset', 'staff_csv_import', 'branch_csv_import',
        'workbook_import',
    }
    context.update({
        'live_enabled': bool(user.is_authenticated and view in full | partial),
        'live_interval': 5000 if view in fast else 30000,
        'live_full_page': view in full,
    })
    return context


def _low_stock_count(user, profile):
    """Products at or under their alert level: the user's branch, or every branch for admins."""
    if not user.is_authenticated or not (user.is_superuser or (profile and profile.role in ('ADMIN', 'GENERAL_MANAGER', 'MANAGER'))):
        return 0
    from .inventory import low_stock
    from .models import Branch
    if user.is_superuser or profile.role in ('ADMIN', 'GENERAL_MANAGER'):
        branches = Branch.objects.filter(active=True)
    else:
        branch = working_branch(user) or profile.branch
        if branch is None:
            return 0
        branches = [branch]
    return low_stock(branches).count()
