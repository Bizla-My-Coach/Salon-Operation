from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Service, Visit, VisitStaffService
from . import test_simple_visit

_flow = test_simple_visit.SimpleVisitFlowTests


@override_settings(SIMPLE_VISIT_FLOW=True, SIMPLE_VISIT_MANI_PEDI=True,
                   STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class VisitStaffServiceTests(TestCase):
    # Reuse the simple visit helpers without re-running that suite's tests.
    create_customer = _flow.create_customer
    key = _flow.key
    staff = _flow.staff
    record = _flow.record

    def setUp(self):
        test_simple_visit.SimpleVisitFlowTests.setUp(self)
        self.cut = Service.objects.create(code='SER001', name='Haircut', category='Hair')
        self.gold = Service.objects.create(code='SER002', name='Gold Facial', category='Facial')
        self.off = Service.objects.create(code='SER003', name='Old Spa', category='Hair', active=False)

    def services(self, visit, user=None):
        rows = VisitStaffService.objects.filter(visit=visit)
        if user:
            rows = rows.filter(employee=user)
        return sorted(rows.values_list('service__name', flat=True))

    def hair(self, key, **extra):
        return {f'cat_{key}': 'HAIR', f'type_{key}_HAIR': 'WAVY', **extra}

    def test_manager_adds_services_per_staff_and_staff_see_them(self):
        visit = self.create_customer()
        key = self.key(visit)
        page = self.client.get(reverse('assign_staff', args=[visit.pk]))
        self.assertContains(page, '+ Service')
        self.assertContains(page, '"label": "Gold Facial \\u00b7 Facial \\u00b7 SER002"')
        self.assertNotContains(page, 'Old Spa')
        # Adding a service alone also selects the staff member; inactive or unknown ids are ignored.
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, self.anu, 'HAIR'), f'service_{key}_{self.anu.pk}': [self.cut.pk, self.cut.pk, 9999],
            f'service_{key}_{self.bina.pk}': [self.gold.pk, self.off.pk],
        })
        self.assertEqual(self.services(visit, self.anu), ['Haircut'])
        self.assertEqual(self.services(visit, self.bina), ['Gold Facial'])
        self.assertTrue(visit.category_assignments.filter(employee=self.bina).exists())
        board = self.client.get(reverse('manager_dashboard'))
        self.assertContains(board, 'Gold Facial <small>· Bina</small>', html=False)

        self.client.force_login(self.anu)
        page = self.client.get(reverse('record_visit', args=[visit.pk]))
        self.assertContains(page, '<span>Haircut</span>')
        self.assertNotContains(page, '<span>Gold Facial</span>')
        self.assertContains(page, 'Optional')

    def test_staff_can_change_services_when_saving(self):
        visit = self.create_customer()
        key = self.key(visit)
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, self.anu), f'service_{key}_{self.anu.pk}': [self.cut.pk]})
        self.client.force_login(self.anu)
        self.record(visit, self.hair(key, **{f'svc_{key}': [self.gold.pk]}))
        self.assertEqual(self.services(visit), ['Gold Facial'])
        self.assertEqual(VisitStaffService.objects.get(visit=visit).added_by, self.anu)
        visit.refresh_from_db()
        self.assertEqual(visit.status, 'CLOSED')

    def test_service_is_optional_when_branch_does_not_track_inventory(self):
        visit = self.create_customer()
        key = self.key(visit)
        self.client.post(reverse('assign_staff', args=[visit.pk]), self.staff(visit, self.anu))
        self.client.force_login(self.anu)
        self.record(visit, self.hair(key))
        visit.refresh_from_db()
        self.assertEqual(visit.status, 'CLOSED')
        self.assertEqual(self.services(visit), [])

    def test_tracking_branch_requires_a_service_on_the_staff_card(self):
        self.branch.track_inventory = True
        self.branch.save()
        visit = self.create_customer()
        key = self.key(visit)
        self.client.post(reverse('assign_staff', args=[visit.pk]), self.staff(visit, self.anu))
        self.client.force_login(self.anu)
        page = self.client.get(reverse('record_visit', args=[visit.pk]))
        self.assertContains(page, 'Required')
        response = self.record(visit, self.hair(key))
        self.assertContains(response, 'Add the service you did for Riya.')
        visit.refresh_from_db()
        self.assertEqual(visit.status, 'ASSIGNED')
        self.record(visit, self.hair(key, **{f'svc_{key}': [self.cut.pk]}))
        visit.refresh_from_db()
        self.assertEqual((visit.status, self.services(visit)), ('CLOSED', ['Haircut']))

    def test_unticking_staff_removes_their_services(self):
        visit = self.create_customer()
        key = self.key(visit)
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, self.anu), **self.staff(visit, self.bina), f'service_{key}_{self.anu.pk}': [self.cut.pk]})
        self.client.post(reverse('assign_staff', args=[visit.pk]), self.staff(visit, self.bina))
        self.assertEqual(self.services(visit), [])

    def test_guest_services_are_kept_per_person(self):
        visit = self.create_customer()
        key = self.key(visit)
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, self.anu), 'new_person': 'n1', 'name_n1': 'Anvi',
            f'service_{key}_{self.anu.pk}': [self.cut.pk], f'service_n1_{self.anu.pk}': [self.gold.pk]})
        visit = Visit.objects.get(pk=visit.pk)
        guest = visit.guests.get()
        self.assertEqual(list(VisitStaffService.objects.filter(customer=guest).values_list('service__name', flat=True)),
                         ['Gold Facial'])
        # Removing the guest removes their services too.
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, self.anu), 'remove': f'p{guest.pk}', f'service_{key}_{self.anu.pk}': [self.cut.pk]})
        self.assertEqual(self.services(visit), ['Haircut'])

    def test_branch_report_counts_staff_services(self):
        visit = self.create_customer()
        key = self.key(visit)
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, self.anu), f'service_{key}_{self.anu.pk}': [self.cut.pk, self.gold.pk]})
        self.client.force_login(self.admin)
        page = self.client.get(reverse('branch_reports'), {'period': 'today', 'branch': self.branch.pk})
        self.assertEqual(page.status_code, 200)
        names = [s['service__name'] for s in page.context['top_services']]
        self.assertEqual(sorted(names), ['Gold Facial', 'Haircut'])
        self.assertEqual(page.context['staff'][0]['done'], 2)


del _flow  # keep the simple visit suite from running twice
