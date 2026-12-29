from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse

from . import test_simple_visit
from .inventory import reconcile_visit, service_products
from .models import (
    BranchStock, InventoryItem, OperationalTask, Service, ServiceProduct, StockMovement, SubService, TaskInventory,
)

make_user = test_simple_visit.make_user
_flow = test_simple_visit.SimpleVisitFlowTests


@override_settings(SIMPLE_VISIT_FLOW=True, SIMPLE_VISIT_MANI_PEDI=True,
                   STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class InventoryTests(TestCase):
    create_customer = _flow.create_customer
    key = _flow.key
    staff = _flow.staff
    record = _flow.record

    def setUp(self):
        test_simple_visit.SimpleVisitFlowTests.setUp(self)
        self.branch.track_inventory = True
        self.branch.save()
        self.cut = Service.objects.create(code='SER001', name='Haircut', category='Hair')
        self.facial = Service.objects.create(code='SER002', name='Gold Facial', category='Facial')
        self.shampoo = InventoryItem.objects.create(code='PRD0001', name='Shampoo', base_unit='ml',
                                                    purchase_pack_quantity=Decimal('500'), purchase_pack_unit='bottle',
                                                    low_stock_level=Decimal('200'))
        self.gold = InventoryItem.objects.create(code='PRD0002', name='Gold cream', base_unit='g')
        ServiceProduct.objects.create(service=self.cut, item=self.shampoo, quantity=Decimal('20'))
        ServiceProduct.objects.create(service=self.facial, item=self.gold, quantity=Decimal('10'))
        self.cut.products_customised = self.facial.products_customised = True
        self.cut.save()
        self.facial.save()

    def on_hand(self, item, branch=None):
        row = BranchStock.objects.filter(branch=branch or self.branch, item=item).first()
        return row.quantity if row else Decimal('0')

    def stock_in(self, item, amount, unit='base', user=None, **extra):
        self.client.force_login(user or self.manager)
        return self.client.post(reverse('inventory_stock_in'), {'item': item.pk, 'amount': amount, 'unit': unit, **extra})

    def serve(self, services, staff=None):
        """Manager sends the customer to Anu with services; Anu saves Hair."""
        staff = staff or self.anu
        visit = self.create_customer()
        key = self.key(visit)
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, staff), f'service_{key}_{staff.pk}': [s.pk for s in services]})
        self.client.force_login(staff)
        self.record(visit, {f'cat_{key}': 'HAIR', f'type_{key}_HAIR': 'WAVY',
                            f'svc_{key}': [s.pk for s in services]})
        return visit

    def test_stock_in_by_units_and_packs(self):
        self.stock_in(self.shampoo, '2', 'pack', note='Bill 44')
        self.stock_in(self.shampoo, '150')
        self.assertEqual(self.on_hand(self.shampoo), Decimal('1150'))
        move = StockMovement.objects.filter(kind='IN').order_by('id').first()
        self.assertEqual((move.quantity, move.note, move.created_by), (Decimal('1000'), 'Bill 44', self.manager))
        response = self.stock_in(self.gold, '1', 'pack')
        self.assertEqual(self.on_hand(self.gold), 0)
        self.assertContains(self.client.get(reverse('inventory_stock')), 'has no pack size yet')
        self.assertEqual(response.status_code, 302)

    def test_saved_service_takes_products_and_removing_it_gives_them_back(self):
        self.stock_in(self.shampoo, '1', 'pack')
        visit = self.serve([self.cut, self.facial])
        self.assertEqual(self.on_hand(self.shampoo), Decimal('480'))
        self.assertEqual(self.on_hand(self.gold), Decimal('-10'))
        use = StockMovement.objects.get(kind='USE', item=self.shampoo)
        self.assertEqual((use.visit, use.employee, use.service, use.customer_id), (visit, self.anu, self.cut, visit.customer_id))
        # Saving again does not take the products twice.
        reconcile_visit(visit)
        self.assertEqual(self.on_hand(self.shampoo), Decimal('480'))
        # The manager removes the facial afterwards: the gold cream comes back.
        self.client.force_login(self.manager)
        key = self.key(visit)
        visit.status = 'IN_PROGRESS'
        visit.save()
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, self.anu), f'service_{key}_{self.anu.pk}': [self.cut.pk]})
        self.assertEqual(self.on_hand(self.gold), 0)
        self.assertEqual(StockMovement.objects.filter(kind='RETURN').count(), 1)

    def test_nothing_is_taken_before_the_staff_saves_the_card(self):
        visit = self.create_customer()
        key = self.key(visit)
        self.client.post(reverse('assign_staff', args=[visit.pk]), {
            **self.staff(visit, self.anu), f'service_{key}_{self.anu.pk}': [self.cut.pk]})
        self.assertFalse(StockMovement.objects.exists())

    def test_branch_without_tracking_keeps_its_stock(self):
        self.branch.track_inventory = False
        self.branch.save()
        self.stock_in(self.shampoo, '100')
        self.serve([self.cut])
        self.assertEqual(self.on_hand(self.shampoo), Decimal('100'))
        self.assertFalse(StockMovement.objects.filter(kind='USE').exists())
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse('inventory_stock')), 'does not track stock yet')

    def test_sop_workbook_list_is_used_until_edited(self):
        spa = Service.objects.create(code='SER003', name='Hair Spa', category='Hair')
        sub = SubService.objects.create(code='SUB1', name='Wash')
        task = OperationalTask.objects.create(external_id='T1', sub_service=sub, name='Wash')
        TaskInventory.objects.create(external_id='TI1', task=task, service=spa, inventory=self.shampoo,
                                     standard_quantity=Decimal('15'), effective_quantity=Decimal('16.5'))
        self.assertEqual(service_products(spa), {self.shampoo: Decimal('16.5')})
        self.client.force_login(self.admin)
        page = self.client.get(reverse('inventory_service_products'), {'service': spa.pk})
        self.assertContains(page, 'From SOP workbook')
        self.client.post(reverse('inventory_service_products'), {
            'service': spa.pk, 'item': [self.shampoo.pk, self.gold.pk, ''], 'quantity': ['12', '3', '']})
        spa.refresh_from_db()
        self.assertTrue(spa.products_customised)
        self.assertEqual(service_products(spa), {self.shampoo: Decimal('12'), self.gold: Decimal('3')})
        bad = self.client.post(reverse('inventory_service_products'), {
            'service': spa.pk, 'item': [self.shampoo.pk, self.shampoo.pk], 'quantity': ['1', '2']})
        self.assertContains(bad, 'listed twice')
        self.client.post(reverse('inventory_service_products'), {'service': spa.pk, 'action': 'reset'})
        spa.refresh_from_db()
        self.assertEqual(service_products(spa), {self.shampoo: Decimal('16.5')})

    def test_stock_count_records_the_difference_and_branch_alert_level(self):
        self.stock_in(self.shampoo, '1000')
        response = self.client.post(reverse('inventory_count'), {
            f'count_{self.shampoo.pk}': '940', f'level_{self.shampoo.pk}': '300', 'note': 'Month end'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.on_hand(self.shampoo), Decimal('940'))
        count = StockMovement.objects.get(kind='COUNT')
        self.assertEqual((count.quantity, count.note), (Decimal('-60'), 'Month end'))
        self.assertEqual(BranchStock.objects.get(item=self.shampoo).low_level, Decimal('300'))
        bad = self.client.post(reverse('inventory_count'), {f'count_{self.shampoo.pk}': 'lots'})
        self.assertContains(bad, 'enter a number of 0 or more')

    def test_low_stock_shows_in_menu_banner_and_filter(self):
        self.stock_in(self.shampoo, '150')  # alert at 200
        self.stock_in(self.gold, '5')       # alert at 0, still fine
        board = self.client.get(reverse('manager_dashboard'))
        self.assertContains(board, '1 product is low or out of stock')
        self.assertContains(board, 'class="nav-alert"')
        page = self.client.get(reverse('inventory_stock'), {'show': 'ALERT'})
        self.assertEqual([r.item.name for r in page.context['rows']], ['Shampoo'])
        self.assertEqual(page.context['counts']['LOW'], 1)

    def test_manager_sees_only_their_branch_and_cannot_edit_products(self):
        self.stock_in(self.shampoo, '70', user=self.admin, branch=self.other.pk)
        self.assertEqual(self.on_hand(self.shampoo, self.other), Decimal('70'))
        self.client.force_login(self.manager)
        page = self.client.get(reverse('inventory_stock'), {'branch': self.other.pk})
        self.assertEqual(page.context['branch'], self.branch)
        self.client.post(reverse('inventory_stock_in'), {'item': self.shampoo.pk, 'amount': '5', 'branch': self.other.pk})
        self.assertEqual(self.on_hand(self.shampoo, self.other), Decimal('70'))
        self.assertEqual(self.on_hand(self.shampoo), Decimal('5'))
        self.assertEqual(self.client.get(reverse('inventory_products')).status_code, 403)
        self.assertEqual(self.client.get(reverse('inventory_branches')).status_code, 403)
        self.client.force_login(self.anu)
        self.assertEqual(self.client.get(reverse('inventory_stock')).status_code, 403)

    def test_admin_adds_and_edits_products(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('inventory_products'), {
            'name': 'Keratin  serum', 'category': 'Hair', 'base_unit': 'ml', 'purchase_pack_quantity': '100',
            'purchase_pack_unit': 'bottle', 'low_stock_level': '50', 'active': 'on'})
        item = InventoryItem.objects.get(name='Keratin serum')
        self.assertTrue(item.code.startswith('PRD'))
        duplicate = self.client.post(reverse('inventory_products'), {
            'name': 'keratin serum', 'base_unit': 'ml', 'low_stock_level': '0'})
        self.assertContains(duplicate, 'already exists')
        self.client.post(reverse('inventory_products'), {
            'edit': item.pk, 'name': 'Keratin serum', 'base_unit': 'ml', 'low_stock_level': '80', 'active': 'on'})
        item.refresh_from_db()
        self.assertEqual(item.low_stock_level, Decimal('80'))

    def test_admin_turns_tracking_on_per_branch(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('inventory_branches'), {'track': [self.other.pk]})
        self.branch.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual((self.branch.track_inventory, self.other.track_inventory), (False, True))

    def test_history_lists_usage(self):
        self.stock_in(self.shampoo, '500')
        self.serve([self.cut])
        self.client.force_login(self.manager)
        page = self.client.get(reverse('inventory_history'), {'days': '7'})
        self.assertContains(page, 'Used in service')
        self.assertEqual(page.context['by_service'], [{'name': 'Haircut', 'count': 1}])
        self.assertEqual(page.context['by_product'][0]['total'], '20')

    def test_branch_report_shows_stock_with_count_adjustments_apart(self):
        self.stock_in(self.shampoo, '1000')
        self.serve([self.cut])  # uses 20 ml
        self.client.force_login(self.manager)
        self.client.post(reverse('inventory_count'), {f'count_{self.shampoo.pk}': '900'})  # 80 ml short
        page = self.client.get(reverse('branch_reports'), {'period': 'today'})
        stock = page.context['stock']
        self.assertEqual([(u['name'], u['text']) for u in stock['used']], [('Shampoo', '20')])
        self.assertEqual([(a['name'], a['text'], a['short']) for a in stock['adjustments']], [('Shampoo', '−80', True)])
        self.assertEqual([(r['name'], r['text']) for r in stock['received']], [('Shampoo', '1000')])
        self.assertContains(page, 'Count adjustments')
        self.assertContains(page, 'Stock count found less than expected for 1 product')
        self.client.force_login(self.admin)
        overview = self.client.get(reverse('branch_reports'), {'period': 'today'})
        row = next(r for r in overview.context['rows'] if r['branch'] == self.branch)
        self.assertEqual((row['stock_shortages'], overview.context['total']['stock_shortages']), (1, 1))


del _flow  # keep the simple visit suite from running twice
