import uuid
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class TimeStamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Branch(TimeStamped):
    code = models.CharField(max_length=20, unique=True)
    store_code = models.CharField(
        max_length=120, unique=True, null=True, blank=True,
        help_text='Google Business Profile store code used to match incoming reviews (for example HS-001).',
    )
    name = models.CharField(max_length=120)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    active = models.BooleanField(default=True)
    track_inventory = models.BooleanField(
        default=False,
        help_text='Staff must add the service they did on every visit card, so stock can be tracked.',
    )

    def __str__(self):
        return f"{self.code} - {self.name}"


class Profile(TimeStamped):
    ROLE_CHOICES = [("ADMIN", "Admin"), ("GENERAL_MANAGER", "General manager"), ("MANAGER", "Manager"), ("EMPLOYEE", "Employee")]
    THEME_CHOICES = [("light", "Light"), ("dark", "Dark")]
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="EMPLOYEE")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, null=True, blank=True)
    employee_code = models.CharField(max_length=30, blank=True)
    job_title = models.CharField(max_length=80, blank=True)
    mobile = models.CharField(max_length=30, blank=True)
    # An unset preference can inherit an existing per-account browser choice.
    theme = models.CharField(max_length=5, choices=THEME_CHOICES, blank=True, default="")
    experience = models.CharField(max_length=80, blank=True)
    salary = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                 validators=[MinValueValidator(0)])
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(salary__isnull=True) | models.Q(salary__gte=0),
            name='nonnegative_staff_salary',
        )]

    def __str__(self):
        return f"{self.user.username} ({self.role})"


class SOPWorkbookImport(models.Model):
    """Private, short-lived staging plus an audit/master-data recovery snapshot."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="sop_imports")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    filename = models.CharField(max_length=160)
    sha256 = models.CharField(max_length=64)
    workbook = models.BinaryField(default=bytes, editable=False)
    master_digest = models.CharField(max_length=64)
    summary = models.CharField(max_length=2000)
    status = models.CharField(max_length=12, default="PENDING", choices=[
        ("PENDING", "Awaiting confirmation"), ("APPLIED", "Imported"),
        ("EXPIRED", "Expired"), ("CANCELLED", "Cancelled"),
    ])
    applied_at = models.DateTimeField(null=True, blank=True)
    master_snapshot = models.BinaryField(default=bytes, editable=False)
    # What the upload will change, worked out during validation: changed
    # services in plain language and new/changed/removed rows per sheet.
    preview = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]


class SOPVersion(models.Model):
    """Immutable per-service record of the ordered sub-service flow."""

    SOURCES = [
        ("BASELINE", "Before first tracked change"), ("EDITOR", "Edited in service catalogue"),
        ("WORKBOOK", "Workbook import"), ("RESTORE", "Restored version"),
    ]
    service = models.ForeignKey("Service", on_delete=models.CASCADE, related_name="sop_versions")
    number = models.PositiveIntegerField()
    source = models.CharField(max_length=12, choices=SOURCES)
    # [{"code": "SUB010", "name": "Hair wash", "mandatory": true}, ...] in execution order.
    steps = models.JSONField(default=list)
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="sop_versions")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["service", "-number"]
        unique_together = ("service", "number")

    def __str__(self):
        return f"{self.service.code} v{self.number}"


class StaffCSVImport(models.Model):
    """Private, expiring account-creation preview; never stores plaintext passwords."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='staff_csv_imports')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    filename = models.CharField(max_length=160)
    sha256 = models.CharField(max_length=64)
    rows = models.JSONField(default=list, editable=False)
    row_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=12, default='PENDING', choices=[
        ('PENDING', 'Awaiting confirmation'), ('APPLIED', 'Imported'),
        ('EXPIRED', 'Expired'), ('CANCELLED', 'Cancelled'),
    ])
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class BranchCSVImport(models.Model):
    """Owner-bound branch/chair preview, cleared when applied or discarded."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='branch_csv_imports')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    filename = models.CharField(max_length=160)
    sha256 = models.CharField(max_length=64)
    master_digest = models.CharField(max_length=64)
    plan = models.JSONField(default=dict, editable=False)
    summary = models.JSONField(default=dict, editable=False)
    status = models.CharField(max_length=12, default='PENDING', choices=[
        ('PENDING', 'Awaiting confirmation'), ('APPLIED', 'Imported'),
        ('EXPIRED', 'Expired'), ('CANCELLED', 'Cancelled'),
    ])
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class BranchDuty(TimeStamped):
    """One person's effective workplace for one local calendar day.

    An explicit leave record overrides the home branch. One row per person/day
    makes conflicting simultaneous branch assignments impossible at the DB level.
    """

    STATUS_CHOICES = [("WORK", "Working"), ("LEAVE", "On leave")]
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="branch_duties")
    date = models.DateField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="WORK")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, null=True, blank=True)
    updated_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="roster_changes")

    class Meta:
        ordering = ["date", "user__username"]
        constraints = [
            models.UniqueConstraint(fields=["user", "date"], name="one_branch_duty_per_person_day"),
            models.CheckConstraint(
                condition=(models.Q(status="WORK", branch__isnull=False) | models.Q(status="LEAVE", branch__isnull=True)),
                name="valid_branch_duty_status_branch",
            ),
        ]

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.status == "WORK" and not self.branch_id:
            raise ValidationError({"branch": "Choose a working branch."})
        if self.status == "LEAVE" and self.branch_id:
            raise ValidationError({"branch": "Leave must not have a working branch."})

    def __str__(self):
        return f"{self.user} - {self.date}: {self.branch or self.get_status_display()}"


class Chair(TimeStamped):
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="chairs")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80)
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("branch", "code")

    def __str__(self):
        return f"{self.branch.code} - {self.name}"


class Service(TimeStamped):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=160)
    category = models.CharField(max_length=80, blank=True)
    customer_type = models.CharField(max_length=30, blank=True)
    service_type = models.CharField(max_length=60, blank=True)
    standard_duration_minutes = models.PositiveIntegerField(default=30)
    current_version = models.CharField(max_length=20, blank=True)
    base_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    # Set once an admin edits the product list in the app; until then the
    # SOP workbook's task inventory is used for stock deduction.
    products_customised = models.BooleanField(default=False)

    class Meta:
        ordering = ["category", "name"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class SubService(TimeStamped):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=160)
    category = models.CharField(max_length=80, blank=True)
    standard_output_quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    output_unit = models.CharField(max_length=30, blank=True)
    procedure_notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class ServiceDetail(TimeStamped):
    external_id = models.CharField(max_length=30, unique=True)
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="service_details")
    sub_service = models.ForeignKey(SubService, on_delete=models.PROTECT, related_name="service_details")
    sequence = models.PositiveIntegerField(default=10)
    required_quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    mandatory = models.BooleanField(default=True)
    # Lets staff skip this step (with a reason) in this service only, even when
    # the shared operational task itself is not skippable.
    can_skip = models.BooleanField(default=False)
    mapping_status = models.CharField(max_length=50, blank=True)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "id"]
        unique_together = ("service", "sub_service", "sequence")

    def __str__(self):
        return f"{self.service.name} #{self.sequence} {self.sub_service.name}"


class OperationalTask(TimeStamped):
    external_id = models.CharField(max_length=30, unique=True)
    sub_service = models.ForeignKey(SubService, on_delete=models.CASCADE, related_name="tasks")
    sequence = models.PositiveIntegerField(default=10)
    activity_code = models.CharField(max_length=30, blank=True)
    name = models.CharField(max_length=180)
    role_code = models.CharField(max_length=30, blank=True)
    employee_role = models.CharField(max_length=100, blank=True)
    active_labour_minutes = models.PositiveIntegerField(default=0)
    passive_time_minutes = models.PositiveIntegerField(default=0)
    supports_waiting = models.BooleanField(default=False)
    staff_instructions = models.TextField(blank=True)
    required_skill = models.CharField(max_length=100, blank=True)
    allowed_staff_type = models.CharField(max_length=120, blank=True)
    default_customer_type = models.CharField(max_length=30, blank=True)
    is_skippable = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "id"]
        unique_together = ("sub_service", "sequence")

    def __str__(self):
        return f"{self.external_id} - {self.name}"


class ServiceTaskSetting(TimeStamped):
    """Per-service order and skip permission for one task inside a sub-service.

    Operational tasks are shared by every service that uses their sub-service,
    so a service-specific change (wash after cut, wash skippable) lives here.
    """

    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="task_settings")
    task = models.ForeignKey(OperationalTask, on_delete=models.CASCADE, related_name="service_settings")
    position = models.PositiveIntegerField(null=True, blank=True)
    can_skip = models.BooleanField(default=False)

    class Meta:
        unique_together = ("service", "task")

    def __str__(self):
        return f"{self.service.code} · {self.task.external_id}"


class InventoryItem(TimeStamped):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=160)
    category = models.CharField(max_length=80, blank=True)
    source_method = models.CharField(max_length=50, blank=True)
    base_unit = models.CharField(max_length=30, blank=True)
    purchase_pack_quantity = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    purchase_pack_unit = models.CharField(max_length=30, blank=True)
    resource_type = models.CharField(max_length=50, blank=True)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    # Warn when a branch has this much or less (in base units). 0 = only warn when it runs out.
    low_stock_level = models.DecimalField(max_digits=12, decimal_places=3, default=0)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class TaskInventory(TimeStamped):
    external_id = models.CharField(max_length=30, unique=True)
    task = models.ForeignKey(OperationalTask, on_delete=models.CASCADE, related_name="inventory_requirements")
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="task_inventory")
    inventory = models.ForeignKey(InventoryItem, on_delete=models.PROTECT)
    standard_quantity = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    unit = models.CharField(max_length=30, blank=True)
    waste_percent = models.DecimalField(max_digits=7, decimal_places=3, default=0)
    effective_quantity = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    mapping_status = models.CharField(max_length=50, blank=True)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["inventory__name"]


class Equipment(TimeStamped):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=160)
    category = models.CharField(max_length=80, blank=True)
    utility_type = models.CharField(max_length=50, blank=True)
    branch_code = models.CharField(max_length=30, blank=True)
    rated_power_kw = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    water_litres_per_minute = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.code} - {self.name}"


class TaskEquipment(TimeStamped):
    external_id = models.CharField(max_length=30, unique=True)
    task = models.ForeignKey(OperationalTask, on_delete=models.CASCADE, related_name="equipment_requirements")
    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT)
    quantity_required = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    equipment_usage_minutes = models.PositiveIntegerField(default=0)
    utility_type = models.CharField(max_length=50, blank=True)
    utility_minutes = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["equipment__name"]


# Kept for backward compatibility with the existing CSV import and demo seed.
class SOPTask(TimeStamped):
    PHASES = [("BEFORE", "Before service"), ("DURING", "During service"), ("FINISHING", "Finishing"), ("AFTER", "After service")]
    TYPES = [("SERVICE", "Service step"), ("CONSULT", "Consultation"), ("HYGIENE", "Cleaning / sanitization"), ("TOWEL", "Towel / laundry"), ("QUALITY", "Quality check"), ("RECOMMEND", "Recommendation")]
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="sop_tasks")
    sequence = models.PositiveIntegerField(default=10)
    phase = models.CharField(max_length=20, choices=PHASES, default="DURING")
    task_type = models.CharField(max_length=20, choices=TYPES, default="SERVICE")
    title = models.CharField(max_length=160)
    instructions = models.TextField(blank=True)
    required = models.BooleanField(default=True)
    can_skip = models.BooleanField(default=False)
    skip_reason_required = models.BooleanField(default=True)
    quick_action = models.BooleanField(default=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "id"]
        unique_together = ("service", "sequence")

    def __str__(self):
        return f"{self.service.name} #{self.sequence} {self.title}"


class Customer(TimeStamped):
    name = models.CharField(max_length=120)
    mobile = models.CharField(max_length=30, blank=True, db_index=True)
    email = models.EmailField(blank=True)
    notes = models.TextField(blank=True)
    # Latest type picked on a picture card in the simple visit flow; the full
    # history stays on each VisitAssignment.
    hair_type = models.CharField(max_length=20, blank=True)
    skin_type = models.CharField(max_length=20, blank=True)
    hand_type = models.CharField(max_length=20, blank=True)
    foot_type = models.CharField(max_length=20, blank=True)
    # Latest concerns per category, e.g. {"HAIR": ["DANDRUFF"], "SKIN": ["ACNE", "TAN"]}.
    concerns = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return self.name


class Visit(TimeStamped):
    STATUS = [("WAITING", "Waiting"), ("ASSIGNED", "Assigned"), ("IN_PROGRESS", "In progress"), ("EMPLOYEE_DONE", "Employee completed"), ("VERIFIED", "Manager verified"), ("INVOICED", "Invoiced"), ("CLOSED", "Closed"), ("CANCELLED", "Cancelled")]
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="visits")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="visits")
    token_number = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=30, choices=STATUS, default="WAITING")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="visits_created")
    closed_at = models.DateTimeField(null=True, blank=True)
    # Simple visit flow: family or friends on the same bill.  Each is their own
    # Customer (sharing the main person's phone) so their types are tracked.
    guests = models.ManyToManyField(Customer, blank=True, related_name="guest_visits")
    # One-time tokens from the create and assignment forms.  A repeated press
    # of the same form (slow network, double tap) carries the same token, so
    # the server can recognise it and avoid creating a second visit or a
    # second copy of the newly added services.
    create_token = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    assignment_token = models.UUIDField(null=True, blank=True, editable=False)

    def __str__(self):
        return f"Visit #{self.id} - {self.customer.name} ({self.branch.name})"

    @property
    def is_invoice_ready(self):
        active_services = self.services.exclude(status="CANCELLED")
        return (
            active_services.exists()
            and not active_services.exclude(status="VERIFIED").exists()
            and not Invoice.objects.filter(visit=self, status="COMPLETED").exists()
        )


class VisitAssignment(TimeStamped):
    """Simple visit flow: one staff card on a visit.

    The manager may set the category (Hair, Skin, Mani / Pedi) or leave it for the
    staff member. The staff member taps a picture card to record the customer's
    type and concerns; the visit closes when every card is saved. This replaces
    SOP step execution, verification and invoicing, whose data is untouched.
    """
    STATUS = [("ASSIGNED", "Assigned"), ("DONE", "Type recorded"), ("CANCELLED", "Cancelled")]
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="category_assignments")
    # The person on the visit this card is for: the main customer or a family / friend guest.
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="type_cards", null=True, blank=True)
    # Blank until the staff member chooses Hair, Skin or Mani / Pedi on the card.
    category = models.CharField(max_length=10, blank=True)
    employee = models.ForeignKey(User, on_delete=models.PROTECT, related_name="category_assignments")
    assigned_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="category_assignments_made")
    status = models.CharField(max_length=12, choices=STATUS, default="ASSIGNED")
    assigned_at = models.DateTimeField(default=timezone.now)
    selected_type = models.CharField(max_length=20, blank=True)
    concerns = models.JSONField(default=list, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["visit_id", "id"]
        indexes = [models.Index(fields=["employee", "status"])]

    @property
    def category_label(self):
        from .customer_types import CATEGORIES
        from .customer_types import NAILS, NAILS_LABEL
        if self.category == NAILS:
            return NAILS_LABEL
        return CATEGORIES.get(self.category, {}).get("label", self.category.title()) if self.category else "Any"

    @property
    def type_label(self):
        from .customer_types import type_label
        return type_label(self.category, self.selected_type)

    @property
    def concern_labels(self):
        from .customer_types import concern_labels
        return concern_labels(self.category, self.concerns)

    @property
    def person(self):
        return self.customer or self.visit.customer

    @property
    def self_assigned(self):
        return self.assigned_by_id == self.employee_id

    def __str__(self):
        return f"Visit #{self.visit_id} {self.category} - {self.employee}"


class VisitStaffService(TimeStamped):
    """Simple visit flow: a catalogue service one staff member does for one person on a visit.

    Optional for most branches. The manager can add it when assigning staff, and
    the staff member can add or remove services when saving their card. Branches
    that track inventory require at least one per saved card.
    """
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="staff_services")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="staff_services")
    employee = models.ForeignKey(User, on_delete=models.PROTECT, related_name="visit_staff_services")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="visit_staff_services")
    added_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="visit_staff_services_added")

    class Meta:
        ordering = ["visit_id", "id"]
        constraints = [models.UniqueConstraint(fields=["visit", "customer", "employee", "service"],
                                               name="one_staff_service_per_person")]
        indexes = [models.Index(fields=["employee", "created_at"])]

    def __str__(self):
        return f"Visit #{self.visit_id} {self.service.name} - {self.employee}"


class VisitService(TimeStamped):
    STATUS = [("ASSIGNED", "Assigned"), ("IN_PROGRESS", "In progress"), ("PAUSED", "Paused"), ("EMPLOYEE_DONE", "Employee completed"), ("VERIFIED", "Manager verified"), ("CANCELLED", "Cancelled")]
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="services")
    service = models.ForeignKey(Service, on_delete=models.PROTECT)
    order_number = models.PositiveIntegerField(default=1)
    employee = models.ForeignKey(User, on_delete=models.PROTECT, related_name="assigned_services")
    chair = models.ForeignKey(Chair, on_delete=models.SET_NULL, null=True, blank=True)
    assigned_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="service_assignments")
    status = models.CharField(max_length=30, choices=STATUS, default="ASSIGNED")
    assigned_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    employee_completed_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    employee_notes = models.TextField(blank=True)
    manager_notes = models.TextField(blank=True)
    verified_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="verified_services"
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="cancelled_services"
    )
    cancellation_reason = models.CharField(max_length=250, blank=True)
    replaces = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="replacements"
    )

    class Meta:
        ordering = ["visit_id", "order_number", "id"]

    def __str__(self):
        return f"Visit #{self.visit_id} - {self.visit.customer.name} - #{self.order_number} {self.service.name}"

    @property
    def progress_percent(self):
        total = getattr(self, "task_total", None)
        done = getattr(self, "task_done", None)
        if total is None:
            total = self.tasks.count()
            done = self.tasks.filter(status__in=["COMPLETED", "SKIPPED"]).count()
        return int(done * 100 / total) if total else 0


class VisitTask(TimeStamped):
    STATUS = [("PENDING", "Pending"), ("IN_PROGRESS", "In progress"), ("WAITING", "Processing / setting"), ("COMPLETED", "Completed"), ("SKIPPED", "Skipped"), ("CANCELLED", "Cancelled")]
    visit_service = models.ForeignKey(VisitService, on_delete=models.CASCADE, related_name="tasks")
    source_task = models.ForeignKey(SOPTask, on_delete=models.SET_NULL, null=True, blank=True)
    source_operational_task = models.ForeignKey(OperationalTask, on_delete=models.SET_NULL, null=True, blank=True)
    sequence = models.PositiveIntegerField()
    sub_service_name = models.CharField(max_length=160, blank=True)
    phase = models.CharField(max_length=20, choices=SOPTask.PHASES)
    task_type = models.CharField(max_length=20, choices=SOPTask.TYPES)
    title = models.CharField(max_length=180)
    instructions = models.TextField(blank=True)
    active_labour_minutes = models.PositiveIntegerField(default=0)
    passive_time_minutes = models.PositiveIntegerField(default=0)
    supports_waiting = models.BooleanField(default=False)
    staff_instructions = models.TextField(blank=True)
    required = models.BooleanField(default=True)
    can_skip = models.BooleanField(default=False)
    skip_reason_required = models.BooleanField(default=True)
    status = models.CharField(max_length=20, choices=STATUS, default="PENDING")
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    skip_reason = models.CharField(max_length=250, blank=True)
    note = models.TextField(blank=True)
    performed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ["sequence", "id"]
        unique_together = ("visit_service", "sequence")

    def __str__(self):
        return f"Visit #{self.visit_service.visit_id} - {self.visit_service.visit.customer.name} - {self.title}"

    def measured_seconds(self, kind):
        now = timezone.now()
        return int(sum(max(((s.ended_at or now) - s.started_at).total_seconds(), 0)
                       for s in self.timing_segments.all() if s.kind == kind))

    @property
    def labour_seconds(self):
        return self.measured_seconds("ACTIVE")

    @property
    def waiting_seconds(self):
        return self.measured_seconds("WAITING")


class TaskTimingSegment(models.Model):
    """Actual measured intervals, independent of workbook standard minutes."""
    task = models.ForeignKey(VisitTask, on_delete=models.CASCADE, related_name="timing_segments")
    kind = models.CharField(max_length=10, choices=[("ACTIVE", "Hands-on"), ("WAITING", "Waiting")])
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["started_at", "id"]
        constraints = [models.UniqueConstraint(fields=["task"], condition=models.Q(ended_at__isnull=True), name="one_open_task_timing_segment")]


class Invoice(TimeStamped):
    NUMBER_PREFIX = 'INV/26-27/'
    STATUS = [("DRAFT", "Draft"), ("COMPLETED", "Completed"), ("VOID", "Void")]
    visit = models.OneToOneField(Visit, on_delete=models.CASCADE, related_name="invoice")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='invoices', editable=False)
    invoice_number = models.CharField(max_length=50)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    payment_method = models.CharField(max_length=50, blank=True)
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT)
    status = models.CharField(max_length=20, choices=STATUS, default="COMPLETED")
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['branch', 'invoice_number'], name='unique_invoice_number_per_branch',
        )]

    def clean(self):
        super().clean()
        if self.visit_id:
            from django.core.exceptions import ValidationError

            self.branch_id = self.visit.branch_id
            if Invoice.objects.filter(branch_id=self.branch_id, invoice_number=self.invoice_number).exclude(pk=self.pk).exists():
                raise ValidationError({'invoice_number': 'This invoice number is already in use in this branch.'})

    def save(self, *args, **kwargs):
        self.branch_id = self.visit.branch_id
        if kwargs.get('update_fields') is not None:
            kwargs['update_fields'] = set(kwargs['update_fields']) | {'branch'}
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.invoice_number} - {self.visit.customer.name} (Visit #{self.visit_id})"


class FeedbackQuestion(TimeStamped):
    text = models.CharField(max_length=220)
    sequence = models.PositiveIntegerField(default=10)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "id"]

    def __str__(self):
        return self.text


class VisitRating(TimeStamped):
    """Simple visit flow: the customer taps 1-5 stars on the staff member's phone after the visit."""
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="ratings")
    employee = models.ForeignKey(User, on_delete=models.PROTECT, related_name="visit_ratings")
    stars = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])

    class Meta:
        constraints = [models.UniqueConstraint(fields=["visit", "employee"], name="one_rating_per_visit_staff")]

    def __str__(self):
        return f"{self.stars}/5 - visit #{self.visit_id}"


class Feedback(TimeStamped):
    visit = models.OneToOneField(Visit, on_delete=models.CASCADE, related_name="feedback")
    public_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    suggestion = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Feedback #{self.pk} - {self.visit.customer.name} (Visit #{self.visit_id})"


class FeedbackAnswer(models.Model):
    feedback = models.ForeignKey(Feedback, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(FeedbackQuestion, on_delete=models.PROTECT)
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])

    class Meta:
        unique_together = ("feedback", "question")

    def __str__(self):
        return f"{self.feedback.visit.customer.name} - {self.rating}/5 (Visit #{self.feedback.visit_id})"


def review_snapshot_expiry():
    return timezone.now() + timedelta(days=30)


class ReviewCase(TimeStamped):
    """Internal work record; source review content lives in an expiring snapshot."""
    STATUS = [('NEW', 'New'), ('ACKNOWLEDGED', 'Acknowledged'), ('IN_PROGRESS', 'In progress'),
              ('WAITING', 'Waiting'), ('READY', 'Ready to close'), ('CLOSED', 'Closed')]
    OUTCOMES = [('RESOLVED', 'Resolved'), ('PARTIAL', 'Partially resolved'),
                ('UNRESOLVED', 'Unresolved'), ('NOT_ACTIONABLE', 'Not actionable')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='review_cases')
    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='review_cases')
    source_key = models.CharField(max_length=200, unique=True, default=uuid.uuid4)
    synthetic = models.BooleanField(default=False, db_index=True)
    subject = models.CharField(max_length=180)
    customer_label = models.CharField(max_length=120, blank=True)
    service_description = models.TextField(blank=True, max_length=3000)
    status = models.CharField(max_length=20, choices=STATUS, default='NEW', db_index=True)
    received_at = models.DateTimeField(default=timezone.now, db_index=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    sensitive = models.BooleanField(default=False)
    case_followup_requires_human = models.BooleanField(default=True)
    requires_senior_closure = models.BooleanField(default=False)
    requires_senior_followup = models.BooleanField(default=False)
    ai_requires_human_review = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)
    closure_summary = models.TextField(blank=True, max_length=3000)
    closure_outcome = models.CharField(max_length=20, choices=OUTCOMES, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='review_cases_closed')

    class Meta:
        ordering = ['received_at', 'id']
        indexes = [models.Index(fields=['branch', 'synthetic', 'status'])]

    @property
    def reference(self):
        return f'RV-{str(self.pk)[:8].upper()}'

    def __str__(self):
        return f'{self.reference} · {self.subject}'


class ReviewSnapshot(models.Model):
    case = models.OneToOneField(ReviewCase, on_delete=models.CASCADE, related_name='snapshot')
    text = models.TextField(blank=True, max_length=6000)
    rating = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    fetched_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(default=review_snapshot_expiry)

    @property
    def available(self):
        return self.expires_at > timezone.now()


class ReviewIssue(TimeStamped):
    STATUS = [('NEW', 'New'), ('ACKNOWLEDGED', 'Acknowledged'), ('IN_PROGRESS', 'In progress'),
              ('WAITING', 'Waiting'), ('RESOLVED', 'Resolved'),
              ('CLOSED_UNRESOLVED', 'Closed unresolved'), ('NOT_ACTIONABLE', 'Not actionable')]
    TERMINAL = ('RESOLVED', 'CLOSED_UNRESOLVED', 'NOT_ACTIONABLE')
    PRIORITIES = [('LOW', 'Low'), ('NORMAL', 'Normal'), ('HIGH', 'High'), ('URGENT', 'Urgent')]
    CATEGORIES = [('WAITING', 'Waiting time'), ('SERVICE', 'Service quality'), ('STAFF', 'Staff communication'),
                  ('BILLING', 'Billing'), ('HYGIENE', 'Hygiene'), ('HEALTH', 'Injury / health'),
                  ('CONDUCT', 'Sensitive conduct'), ('OTHER', 'Other')]
    CONFIRMATION = [('UNKNOWN', 'Unknown'), ('CONFIRMED', 'Customer confirmed'),
                    ('NOT_CONFIRMED', 'Not confirmed'), ('NOT_CONTACTABLE', 'Not contactable')]
    CUSTOMER_FOLLOWUP = [('NOT_CONTACTED', 'Not contacted'), ('AWAITING_REPLY', 'Awaiting reply'), ('CONTACTED', 'Contacted')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(ReviewCase, on_delete=models.CASCADE, related_name='issues')
    category = models.CharField(max_length=20, choices=CATEGORIES)
    reported_issue = models.TextField(max_length=2000)
    ai_priority = models.CharField(max_length=10, choices=PRIORITIES, blank=True)
    confirmed_priority = models.CharField(max_length=10, choices=PRIORITIES, blank=True)
    assignee = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='review_issues')
    status = models.CharField(max_length=24, choices=STATUS, default='NEW', db_index=True)
    action_summary = models.TextField(blank=True, max_length=3000)
    outcome = models.TextField(blank=True, max_length=3000)
    evidence_reference = models.CharField(max_length=250, blank=True)
    customer_confirmation = models.CharField(max_length=20, choices=CONFIRMATION, default='UNKNOWN')
    customer_followup = models.CharField(max_length=20, choices=CUSTOMER_FOLLOWUP, default='NOT_CONTACTED')
    followup_submitted_at = models.DateTimeField(null=True, blank=True)
    followup_submitted_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='review_followups_submitted')
    waiting_reason = models.CharField(max_length=20, blank=True, choices=[
        ('CUSTOMER', 'Waiting for customer'), ('INTERNAL', 'Internal follow-up'), ('EXTERNAL', 'External assistance')])
    next_review_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='review_issues_completed')
    cycle = models.PositiveIntegerField(default=1)
    aws_issue_id = models.CharField(max_length=120, blank=True)
    source_active = models.BooleanField(default=True)
    source_review_updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at', 'id']
        constraints = [models.UniqueConstraint(fields=['case', 'aws_issue_id'],
            condition=~models.Q(aws_issue_id=''), name='unique_aws_issue_per_case')]

    @property
    def is_terminal(self):
        return self.status in self.TERMINAL

    @property
    def overdue(self):
        return not self.is_terminal and self.due_at is not None and self.due_at < timezone.now()

    @property
    def staff_followup_label(self):
        if self.status == 'RESOLVED':
            return 'Completed'
        if self.status in ('NEW', 'ACKNOWLEDGED'):
            return 'Not started'
        if self.status in self.TERMINAL:
            return self.get_status_display()
        if self.status == 'WAITING':
            return 'Awaiting follow-up'
        return 'In progress'


class ReviewActivity(models.Model):
    case = models.ForeignKey(ReviewCase, on_delete=models.CASCADE, related_name='activities')
    issue = models.ForeignKey(ReviewIssue, on_delete=models.SET_NULL, null=True, blank=True)
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True)
    action = models.CharField(max_length=60)
    note = models.TextField(blank=True, max_length=6000)
    from_status = models.CharField(max_length=24, blank=True)
    to_status = models.CharField(max_length=24, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at', '-id']


class ReviewReply(TimeStamped):
    STATUS = [('NONE', 'No draft'), ('DRAFT', 'Draft'), ('AWAITING_APPROVAL', 'Awaiting approval'),
              ('APPROVED', 'Approved internally'), ('NO_REPLY', 'No public reply planned')]
    case = models.OneToOneField(ReviewCase, on_delete=models.CASCADE, related_name='reply')
    text = models.TextField(blank=True, max_length=4000)
    revision = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=24, choices=STATUS, default='NONE')
    author = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='review_reply_drafts')
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='review_replies_approved')
    approved_at = models.DateTimeField(null=True, blank=True)


class ReviewAcknowledgement(TimeStamped):
    """Trusted template intent; preview never dispatches it to Google."""
    STATUS = [('HELD', 'Pending manager assignment'), ('PREVIEW', 'Ready in preview · not sent'),
              ('QUEUED', 'Queued'), ('SUBMITTED', 'Submitted · visibility unconfirmed'),
              ('PUBLISHED', 'Publication confirmed'), ('FAILED', 'Failed'),
              ('UNKNOWN', 'Unknown · reconcile before retry'), ('NO_REPLY', 'No acknowledgement planned')]
    case = models.OneToOneField(ReviewCase, on_delete=models.CASCADE, related_name='acknowledgement')
    intent_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    template_key = models.CharField(max_length=60)
    policy_version = models.CharField(max_length=40, default='ack-preview-v1')
    text = models.TextField(blank=True, max_length=1000)
    status = models.CharField(max_length=20, choices=STATUS, default='HELD')
    assignment_confirmed_at = models.DateTimeField(null=True, blank=True)
    assigned_manager = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True)
    source_fetched_at = models.DateTimeField(null=True, blank=True)
    acknowledgement_sent_at = models.DateTimeField(null=True, blank=True)
    publication_confirmed_at = models.DateTimeField(null=True, blank=True)


class ReviewNotification(TimeStamped):
    case = models.ForeignKey(ReviewCase, on_delete=models.CASCADE, related_name='notifications')
    recipient = models.ForeignKey(User, on_delete=models.PROTECT)
    dedupe_key = models.CharField(max_length=200, unique=True)
    status = models.CharField(max_length=12, default='PENDING', choices=[
        ('PENDING', 'Pending delivery'), ('PREVIEW', 'Preview only · no delivery'), ('DELIVERED', 'Delivered')])
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['recipient', 'read_at', '-created_at'], name='review_alert_rec_read_idx')]


REVIEW_ENVIRONMENTS = [('production', 'Production'), ('sandbox', 'Sandbox')]
PUBLICATION_STATES = [(s, s.replace('_', ' ').title()) for s in
    ('pending', 'submitted', 'published', 'failed', 'uncertain', 'superseded', 'skipped', 'human_review')]


class GoogleReviewLocation(TimeStamped):
    """Trusted location mapping, also used as a fallback for events without a store code."""
    environment = models.CharField(max_length=12, choices=REVIEW_ENVIRONMENTS)
    location_name = models.CharField(max_length=300)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['environment', 'location_name'], name='unique_google_location_env')]

    def __str__(self):
        return f'{self.environment}: {self.location_name} → {self.branch}'


class GoogleReview(TimeStamped):
    STAFF_FOLLOWUP = [('NEW', 'Not discussed'), ('IN_PROGRESS', 'In progress'),
        ('WAITING', 'Awaiting follow-up'), ('RESOLVED', 'Resolved'),
        ('CLOSED_UNRESOLVED', 'Unresolved'), ('NOT_ACTIONABLE', 'Not actionable')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    environment = models.CharField(max_length=12, choices=REVIEW_ENVIRONMENTS, db_index=True)
    review_name = models.CharField(max_length=400)
    account_name = models.CharField(max_length=120)
    location_name = models.CharField(max_length=300)
    google_review_id = models.CharField(max_length=160)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='google_reviews')
    case = models.OneToOneField(ReviewCase, on_delete=models.PROTECT, null=True, blank=True, related_name='google_review')
    star_rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    review_text = models.TextField(blank=True, max_length=6000)
    reviewer_display_name = models.CharField(max_length=120, blank=True)
    reviewer_is_anonymous = models.BooleanField(default=False)
    google_created_at = models.DateTimeField()
    google_updated_at = models.DateTimeField(db_index=True)
    analysis_version = models.CharField(max_length=160)
    result_revision = models.PositiveBigIntegerField(default=0)
    analysis = models.JSONField(default=dict)
    processing = models.JSONField(default=dict)
    analyzed_at = models.DateTimeField()
    profile_key = models.CharField(max_length=120, blank=True)
    version_fingerprint = models.CharField(max_length=64)
    sentiment = models.CharField(max_length=12, choices=[(s, s.title()) for s in ('positive', 'negative', 'mixed', 'neutral', 'unknown')])
    priority = models.CharField(max_length=10, choices=ReviewIssue.PRIORITIES, default='NORMAL')
    requires_human_review = models.BooleanField(default=False)
    needs_followup = models.BooleanField(default=False)
    generated_reply = models.TextField(blank=True, max_length=4000)
    publication_status = models.CharField(max_length=16, choices=PUBLICATION_STATES, default='pending')
    published_text = models.TextField(blank=True, max_length=4000)
    published_at = models.DateTimeField(null=True, blank=True)
    publication_failure_code = models.CharField(max_length=120, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='google_reviews_closed')
    closed_review_version = models.DateTimeField(null=True, blank=True)
    customer_followup = models.CharField(max_length=20, choices=ReviewIssue.CUSTOMER_FOLLOWUP, default='NOT_CONTACTED')
    staff_followup = models.CharField(max_length=24, choices=STAFF_FOLLOWUP, default='NEW')
    justification = models.TextField(blank=True, max_length=3000)
    followup_revision = models.PositiveIntegerField(default=1)
    followup_updated_at = models.DateTimeField(null=True, blank=True)
    followup_updated_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True,
        related_name='google_review_updates')
    CALL_OUTCOMES = [('SPOKE', 'Spoke to customer'), ('NOT_REACHABLE', 'Not reachable')]
    call_outcome = models.CharField(max_length=16, choices=CALL_OUTCOMES, blank=True)
    staff_spoken = models.BooleanField(default=False)
    customer_phone = models.CharField(max_length=20, blank=True)
    auto_closed = models.BooleanField(default=False)

    # Ratings at or below this need a follow-up; so does any review the analysis flags.
    NEGATIVE_MAX_STARS = 3
    AUTO_CLOSE_AFTER = timedelta(hours=24)
    FOLLOWUP_DUE_AFTER = timedelta(hours=24)

    class Meta:
        ordering = ['-google_updated_at', 'id']
        constraints = [models.UniqueConstraint(fields=['environment', 'review_name'], name='unique_google_review_env')]
        indexes = [models.Index(fields=['environment', 'branch', 'sentiment'])]

    @classmethod
    def negative_q(cls):
        return models.Q(star_rating__lte=cls.NEGATIVE_MAX_STARS) | models.Q(needs_followup=True)

    @classmethod
    def closed_q(cls):
        return models.Q(case__closed_at__isnull=False) | models.Q(case__isnull=True, closed_at__isnull=False,
            closed_review_version=models.F('google_updated_at'))

    @property
    def requires_followup(self):
        return self.star_rating <= self.NEGATIVE_MAX_STARS or self.needs_followup

    @property
    def arrived_at(self):
        """When this version of the review reached the app."""
        return max(self.created_at, self.google_updated_at)

    @property
    def auto_close_at(self):
        return self.arrived_at + self.AUTO_CLOSE_AFTER

    @property
    def followup_due_at(self):
        return self.arrived_at + self.FOLLOWUP_DUE_AFTER

    @property
    def followup_overdue(self):
        return self.requires_followup and not self.is_closed and self.followup_due_at < timezone.now()

    @property
    def reviewer_name(self):
        if self.reviewer_is_anonymous:
            return 'Anonymous reviewer'
        return self.reviewer_display_name.strip() or 'Anonymous reviewer'

    @property
    def simple_closed(self):
        return bool(self.closed_at and self.closed_review_version == self.google_updated_at)

    @property
    def is_closed(self):
        return bool(self.case.closed_at) if self.case_id else self.simple_closed

    @property
    def edit_token(self):
        return f'{self.google_updated_at.isoformat()}:{self.followup_revision}:{self.case.version if self.case_id else 0}'

    @property
    def handling_status(self):
        if self.followup_updated_at:
            if self.is_closed:
                return 'Unresolved' if self.staff_followup == 'CLOSED_UNRESOLVED' else 'Closed'
            return {'NEW': 'Open', 'WAITING': 'Awaiting follow-up'}.get(self.staff_followup, 'In progress')
        if self.case_id:
            if self.case.closure_outcome in ('UNRESOLVED', 'PARTIAL'):
                return 'Unresolved'
            if self.case.closed_at:
                return 'Resolved' if self.case.closure_outcome == 'RESOLVED' else 'Closed after follow-up'
            if self.case.issues.filter(status='CLOSED_UNRESOLVED').exists():
                return 'Unresolved'
            return {'NEW': 'Open', 'ACKNOWLEDGED': 'In progress', 'IN_PROGRESS': 'In progress',
                    'WAITING': 'Awaiting follow-up', 'READY': 'Ready to close'}.get(self.case.status, 'Open')
        return 'Closed' if self.simple_closed else 'Open'


class GoogleReviewEvent(models.Model):
    """Immutable source payload and original receipt, including quarantined events."""
    environment = models.CharField(max_length=12, choices=REVIEW_ENVIRONMENTS)
    event_id = models.CharField(max_length=160)
    kind = models.CharField(max_length=16, choices=[('review', 'Review ingestion'), ('publication', 'Publication outcome')])
    fingerprint = models.CharField(max_length=64)
    payload = models.JSONField()
    review_name = models.CharField(max_length=400)
    review = models.ForeignKey(GoogleReview, on_delete=models.PROTECT, null=True, blank=True, related_name='events')
    status = models.CharField(max_length=20, default='committed')
    receipt = models.JSONField(default=dict)
    received_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-received_at', '-id']
        constraints = [models.UniqueConstraint(fields=['environment', 'event_id'], name='unique_google_event_env')]


class GoogleReplyPublication(models.Model):
    event = models.OneToOneField(GoogleReviewEvent, on_delete=models.PROTECT, related_name='publication')
    environment = models.CharField(max_length=12, choices=REVIEW_ENVIRONMENTS)
    review_name = models.CharField(max_length=400)
    review_updated_at = models.DateTimeField()
    analysis_version = models.CharField(max_length=160)
    result_revision = models.PositiveBigIntegerField(default=0)
    evidence_rank = models.PositiveSmallIntegerField(default=0)
    evidence_at = models.DateTimeField(null=True, blank=True)
    observed_at = models.DateTimeField(null=True, blank=True)
    occurred_at = models.DateTimeField()
    status = models.CharField(max_length=16, choices=PUBLICATION_STATES)
    actual_reply_text = models.TextField(blank=True, max_length=4000)
    published_at = models.DateTimeField(null=True, blank=True)
    failure_code = models.CharField(max_length=120, blank=True)
    reply_kind = models.CharField(max_length=60, blank=True)

    class Meta:
        indexes = [models.Index(fields=['environment', 'review_name', 'review_updated_at'])]


class GoogleReviewAction(models.Model):
    review = models.ForeignKey(GoogleReview, on_delete=models.PROTECT, related_name='actions')
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True)
    action = models.CharField(max_length=30)
    note = models.TextField(blank=True, max_length=4000)
    review_version = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)



class InvoiceSettings(models.Model):
    """Admin-set invoice number format used to enter bills and match billing-software exports."""
    invoice_prefix = models.CharField(
        max_length=30, default=Invoice.NUMBER_PREFIX,
        help_text='Everything before the running number, for example INV/26-27/. A bill is saved as prefix + number.')
    amount_tolerance = models.DecimalField(
        max_digits=8, decimal_places=2, default=1, validators=[MinValueValidator(0)],
        help_text='Amounts closer than this (in rupees) count as matching.')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = verbose_name_plural = 'Invoice settings'

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def canonical(self, raw):
        """Return (number in the set format, fits_format) for a bill number from any source."""
        value = ' '.join(str(raw or '').split()).upper()
        prefix = self.invoice_prefix.upper()
        digits = value[len(prefix):] if prefix and value.startswith(prefix) else value
        if digits.isdigit():
            return self.invoice_prefix + (digits.lstrip('0') or '0'), True
        return value, False

    def shared_bill(self, raw):
        """Return (bill number, fits_format) with a shared-visit suffix such as /2 dropped.

        Two visits paid on one bill are entered as 977 and 977/2; both belong to bill 977.
        """
        value = ' '.join(str(raw or '').split()).upper()
        prefix = self.invoice_prefix.upper()
        rest = value[len(prefix):] if prefix and value.startswith(prefix) else value
        head, slash, part = rest.partition('/')
        if slash and head.isdigit() and part.isdigit():
            return self.canonical(head)
        return self.canonical(raw)

    def __str__(self):
        return f'Invoice format {self.invoice_prefix}…'


class SalesReportUpload(models.Model):
    """One billing-software Excel file uploaded for a branch (one day or a whole month)."""
    KINDS = [('INVOICE', 'One row per bill'), ('ITEM', 'One row per service')]
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='sales_uploads')
    file_name = models.CharField(max_length=255)
    kind = models.CharField(max_length=10, choices=KINDS)
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='sales_uploads')
    uploaded_at = models.DateTimeField(auto_now_add=True)
    first_date = models.DateField()
    last_date = models.DateField()
    invoice_count = models.PositiveIntegerField(default=0)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    payment_columns = models.JSONField(default=list, blank=True)
    matched_count = models.PositiveIntegerField(default=0)
    not_in_app_count = models.PositiveIntegerField(default=0)
    amount_diff_count = models.PositiveIntegerField(default=0)
    format_count = models.PositiveIntegerField(default=0)
    no_phone_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-uploaded_at']

    def __str__(self):
        return f'{self.branch.code} {self.file_name}'


class SalesInvoice(models.Model):
    MATCH = [('MATCHED', 'Matched'), ('AMOUNT_DIFF', 'Amount differs'),
             ('NOT_IN_APP', 'Not in app'), ('FORMAT', 'Wrong number format'), ('NO_PHONE', 'No phone on bill')]
    upload = models.ForeignKey(SalesReportUpload, on_delete=models.CASCADE, related_name='invoices')
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='sales_invoices')
    sale_date = models.DateField()
    sold_at = models.DateTimeField(null=True, blank=True)
    raw_number = models.CharField(max_length=60)
    invoice_number = models.CharField(max_length=60)
    customer_name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    sale_type = models.CharField(max_length=30, blank=True)
    staff = models.CharField(max_length=255, blank=True)
    sub_total = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    net_total = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gross_total = models.DecimalField(max_digits=12, decimal_places=2)
    pending = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    # Only the payment columns the file had, e.g. {"UPI": "1300.00", "Wallet": "50.00"}.
    payments = models.JSONField(default=dict, blank=True)
    match_status = models.CharField(max_length=12, choices=MATCH, default='NOT_IN_APP')
    app_invoice = models.ForeignKey(Invoice, on_delete=models.SET_NULL, null=True, blank=True, related_name='sales_rows')
    app_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    # Simple visit flow: visits carry no bill, so a bill is matched to the visit with the same phone that day.
    app_visit = models.ForeignKey('Visit', on_delete=models.SET_NULL, null=True, blank=True, related_name='sales_rows')

    class Meta:
        ordering = ['sale_date', 'sold_at', 'pk']
        indexes = [models.Index(fields=['branch', 'sale_date'])]
        constraints = [models.UniqueConstraint(fields=['branch', 'invoice_number'], name='one_sales_row_per_branch_invoice')]

    def __str__(self):
        return f'{self.branch.code} {self.invoice_number}'


class SalesInvoiceLine(models.Model):
    invoice = models.ForeignKey(SalesInvoice, on_delete=models.CASCADE, related_name='lines')
    row_number = models.PositiveIntegerField()
    item_type = models.CharField(max_length=40, blank=True)
    item_name = models.CharField(max_length=200, blank=True)
    quantity = models.DecimalField(max_digits=8, decimal_places=2, default=1)
    staff = models.CharField(max_length=120, blank=True)
    sub_total = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    net_total = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    gross_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ['row_number']


class ReviewTarget(TimeStamped):
    """Monthly Google review target for one branch, spread over the days of the month.

    Each day gets a share of the month's target in proportion to its weight, so a
    weekend weight of 2 asks for twice as many reviews on a weekend day as on a weekday.
    """
    WEEKDAYS = [(0, 'Monday'), (1, 'Tuesday'), (2, 'Wednesday'), (3, 'Thursday'),
                (4, 'Friday'), (5, 'Saturday'), (6, 'Sunday')]
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='review_targets')
    month = models.DateField(help_text='Any date in the month. It is saved as the 1st of that month.')
    target = models.PositiveIntegerField(help_text='Google reviews wanted from this branch in the month.')
    weekday_weight = models.DecimalField(max_digits=5, decimal_places=2, default=1,
        validators=[MinValueValidator(0)], help_text='Share for each weekday. 1 is normal.')
    weekend_weight = models.DecimalField(max_digits=5, decimal_places=2, default=2,
        validators=[MinValueValidator(0)], help_text='Share for each weekend day. 2 means twice a weekday.')
    weekend_days = models.CharField(max_length=20, default='5,6',
        help_text='Which days count as the weekend.')

    class Meta:
        ordering = ['-month', 'branch__name']
        constraints = [models.UniqueConstraint(fields=['branch', 'month'], name='unique_review_target_month')]

    def __str__(self):
        return f'{self.branch} · {self.month:%b %Y} · {self.target} reviews'

    def save(self, *args, **kwargs):
        self.month = self.month.replace(day=1)
        super().save(*args, **kwargs)

    @property
    def weekend_set(self):
        return {int(d) for d in self.weekend_days.split(',') if d.strip().isdigit()}

    def days(self):
        import calendar
        first = self.month.replace(day=1)
        count = calendar.monthrange(first.year, first.month)[1]
        return [first.replace(day=n) for n in range(1, count + 1)]

    def weight(self, day):
        return self.weekend_weight if day.weekday() in self.weekend_set else self.weekday_weight

    def daily_targets(self):
        """{date: share of the month's target}; shares add up to the target."""
        days = self.days()
        total = sum(self.weight(d) for d in days)
        if not total:
            return {d: 0.0 for d in days}
        return {d: float(self.target * self.weight(d) / total) for d in days}


class ServiceProduct(TimeStamped):
    """A product a service uses, edited in the app (Inventory > Service products)."""
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="products")
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="service_products")
    quantity = models.DecimalField(max_digits=12, decimal_places=3)

    class Meta:
        ordering = ["item__name"]
        constraints = [models.UniqueConstraint(fields=["service", "item"], name="one_product_line_per_service")]

    def __str__(self):
        return f"{self.service.name}: {self.quantity} {self.item.base_unit} {self.item.name}"


class BranchStock(models.Model):
    """How much of a product a branch has now, in the product's base unit."""
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="stock")
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="branch_stock")
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    # Overrides the product's low stock level for this branch when set.
    low_level = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["item__name"]
        constraints = [models.UniqueConstraint(fields=["branch", "item"], name="one_stock_row_per_branch_item")]

    @property
    def alert_level(self):
        return self.low_level if self.low_level is not None else self.item.low_stock_level

    @property
    def state(self):
        if self.quantity <= 0:
            return "OUT"
        if self.quantity <= self.alert_level:
            return "LOW"
        return "OK"

    def __str__(self):
        return f"{self.branch.code} {self.item.name}: {self.quantity}"


class StockMovement(models.Model):
    """Every change to a branch's stock. Quantity is signed: + in, - out."""
    KINDS = [("IN", "Stock in"), ("USE", "Used in service"), ("RETURN", "Service removed"),
             ("COUNT", "Stock count"), ("ADJUST", "Adjustment")]
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="stock_movements")
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=10, choices=KINDS)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    balance_after = models.DecimalField(max_digits=14, decimal_places=3)
    visit = models.ForeignKey(Visit, on_delete=models.SET_NULL, null=True, blank=True, related_name="stock_movements")
    customer = models.ForeignKey(Customer, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    employee = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="stock_used")
    service = models.ForeignKey(Service, on_delete=models.SET_NULL, null=True, blank=True, related_name="stock_movements")
    note = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="stock_movements_made")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["branch", "created_at"]), models.Index(fields=["visit", "kind"])]

    def __str__(self):
        return f"{self.branch.code} {self.kind} {self.quantity} {self.item.name}"
