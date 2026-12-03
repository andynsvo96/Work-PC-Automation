"""Offline Chrome checks for the reachout feedback picker."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
import complicated_emb
import crm_copyright_cancel as worker
import oversize_emb

ROOT = Path(__file__).resolve().parents[1]
READER = '\n'.join((ROOT / 'crm-order-dark-mode-extension' / name).read_text(encoding='utf-8')
                   for name in ('order-scan-reader.js', 'emb-design-reader.js'))


class ComplicatedEmbBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver_path = os.environ.get("CHROMEDRIVER")
        if not driver_path:
            candidates = list((ROOT / ".wdm/drivers/chromedriver").glob("**/chromedriver.exe"))
            if candidates:
                driver_path = str(max(candidates, key=lambda p: p.stat().st_mtime))
        if not driver_path:
            raise unittest.SkipTest("No local ChromeDriver available.")
        options = webdriver.ChromeOptions()
        for arg in ("--headless=new", "--disable-background-networking", "--disable-gpu", "--no-sandbox", "--window-size=1000,900"):
            options.add_argument(arg)
        artifacts = ROOT / "runtime" / "debug"
        artifacts.mkdir(parents=True, exist_ok=True)
        cls.profile = tempfile.TemporaryDirectory(prefix="emb-popup-test-", dir=artifacts)
        cls.addClassCleanup(cls.profile.cleanup)
        options.add_argument(f"--user-data-dir={cls.profile.name}")
        cls.driver = webdriver.Chrome(service=Service(driver_path), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def show_popup(self, designs=None, key="complicated_emb_to_hdd"):
        self.driver.get("about:blank")
        source = (ROOT / "crm-order-dark-mode-extension/content.js").read_text(encoding="utf-8")
        choices = source[source.index("const REACHOUT_ORDER_AUTOMATIONS"):source.index("const STOCK_ISSUE_AUTOMATIONS")]
        popup = source[source.index("function showOrderAutomationConfirmation"):source.index("function createOrderProcessMenuControl")]
        self.driver.execute_script('''
            window.queued = [];
            window.queueManualOrderAutomation = (...args) => window.queued.push({key: args[0].key, data: args[4]});
            window.scanComplicatedEmbDesigns = async () => arguments[0];
            window.scanComplicatedEmbPrintDesigns = async () => arguments[0];
            window.scanOversizeEmbDesigns = async () => arguments[0];
        ''' + choices + popup + '''
            window.embChoice = REACHOUT_ORDER_AUTOMATIONS.find(choice => choice.key === arguments[1]);
            showOrderAutomationConfirmation(window.embChoice, null, null);
        ''', designs or [{"tab_number": 2, "design_name": "Schuti Hats", "print_areas": ["Back"]}], key)
        WebDriverWait(self.driver, 5).until(lambda d: d.find_elements(By.CSS_SELECTOR, 'input[data-emb-tab]'))

    def test_choices_queue_immediately_and_back_abandons(self):
        for label, expected in (("Yes", ["complicated_emb_feedback"]), ("No", ["complicated_emb_to_hdd"]), ("Back", [])):
            with self.subTest(label=label):
                self.show_popup()
                self.assertEqual(self.driver.execute_script("return window.embChoice.label"), "Complicated EMB")
                dialog = self.driver.find_element(By.CSS_SELECTOR, '[role="dialog"]')
                self.assertEqual(dialog.get_attribute("aria-label"), "Feedback required?")
                self.assertNotIn("Queue task", dialog.text)
                self.assertFalse(dialog.find_elements(By.TAG_NAME, "textarea"))
                self.assertEqual(self.driver.execute_script("return window.queued"), [])
                dialog.find_element(By.XPATH, f'.//button[text()="{label}"]').click()
                self.assertEqual(self.driver.execute_script("return window.queued.map(item => item.key)"), expected)
                if expected:
                    self.assertEqual(self.driver.execute_script("return window.queued[0].data.designs"), [{"tab_number": 2, "design_name": "Schuti Hats", "print_areas": ["Back"]}])
                    self.assertEqual(self.driver.execute_script("return window.queued[0].data.print_method"), "hd_digital")
                self.assertFalse(self.driver.find_elements(By.CSS_SELECTOR, '[role="dialog"]'))

    def test_stock_swap_queues_one_reachout_without_a_product_or_reason_picker(self):
        source = (ROOT / "crm-order-dark-mode-extension/content.js").read_text(encoding="utf-8")
        choices = source[source.index("const CANCEL_ORDER_AUTOMATIONS"):source.index("function currentOrderId")]
        close_menus = source[source.index("function closeOrderProcessMenu"):source.index("function queueManualOrderAutomation")]
        controls = source[source.index("function showOrderAutomationConfirmation"):source.index("function ensureOrderProcessorControls")]
        for button in ("Back", "Queue task"):
            with self.subTest(button=button):
                self.driver.get("about:blank")
                self.driver.execute_script('''
                    window.queued = [];
                    const queueManualOrderAutomation = (...args) => window.queued.push({key: args[0].key, data: args[4]});
                    const pendingOrderAutomationRequests = new Set();
                    const currentOrderId = () => "1234567";
                    const crmControlLabel = element => element.textContent.trim().toLowerCase();
                    const manualOrderProcessorButton = () => null;
                    const showStockIssueReachout = () => { throw new Error("Opened the Stock Issue picker"); };
                    document.body.innerHTML = `<div id="contact-panel"><button ng-click="addAccount()">Add account</button></div>`;
                ''' + choices + close_menus + controls + '''
                    ensureSingleOrderSheetScannerControls();
                ''')
                self.driver.find_element(By.ID, "crm-order-reachout-button").click()
                self.driver.find_element(By.CSS_SELECTOR, '[data-crm-order-automation="stock_swap"]').click()
                dialog = self.driver.find_element(By.CSS_SELECTOR, '[role="dialog"]')
                self.assertIn("Queue Stock Swap?", dialog.text)
                self.assertFalse(dialog.find_elements(By.TAG_NAME, "p"))
                self.assertFalse(dialog.find_elements(By.CSS_SELECTOR, "input, textarea"))
                dialog.find_element(By.XPATH, f'.//button[text()="{button}"]').click()
                self.assertEqual(self.driver.execute_script("return window.queued"),
                                 [{"key": "stock_swap", "data": {}}] if button == "Queue task" else [])

    def test_multiple_designs_require_selection_and_share_one_email(self):
        designs = [{"tab_number": 1, "design_name": "A", "print_areas": ["Back"]},
                   {"tab_number": 3, "design_name": "B", "print_areas": ["Front-left Chest"]}]
        self.show_popup(designs)
        yes = self.driver.find_element(By.XPATH, '//button[text()="Yes"]')
        no = self.driver.find_element(By.XPATH, '//button[text()="No"]')
        self.assertFalse(yes.is_enabled())
        self.assertFalse(no.is_enabled())
        for checkbox in self.driver.find_elements(By.CSS_SELECTOR, 'input[data-emb-tab]'):
            checkbox.click()
        yes.click()
        self.assertEqual(self.driver.execute_script('return window.queued'), [{
            "key": "complicated_emb_feedback", "data": {"designs": designs, "print_method": "hd_digital"},
        }])

    def test_embroidery_pickers_queue_only_selected_areas_with_their_designs(self):
        designs = [
            {"tab_number": 1, "design_name": "Logo", "print_areas": ["Front-left Chest", "Back"]},
            {"tab_number": 3, "design_name": "Crest", "print_areas": ["Back"]},
        ]
        for key, label, expected_key in (("oversize_emb_to_hdd", "Queue task", "oversize_emb_to_hdd"),
                                         ("complicated_emb_to_hdd", "Yes", "complicated_emb_feedback"),
                                         ("complicated_emb_to_hdd", "No", "complicated_emb_to_hdd")):
            with self.subTest(key=key, label=label):
                self.show_popup(designs, key=key)
                queue = self.driver.find_element(By.XPATH, f'//button[text()="{label}"]')
                hd = self.driver.find_element(By.CSS_SELECTOR, 'input[value="hd_digital"]')
                screen = self.driver.find_element(By.CSS_SELECTOR, 'input[value="screen_printing"]')
                self.assertTrue(hd.is_selected())
                self.assertFalse(screen.is_selected())
                screen.click()
                self.assertTrue(screen.is_selected())
                self.assertFalse(hd.is_selected())
                hd.click()
                self.assertFalse(screen.is_selected())
                screen.click()
                self.assertEqual(queue.is_enabled(), key == "oversize_emb_to_hdd")
                if key != "oversize_emb_to_hdd":
                    self.driver.find_element(By.CSS_SELECTOR, 'input[data-emb-tab="1"][data-emb-area="1"]').click()
                    self.driver.find_element(By.CSS_SELECTOR, 'input[data-emb-tab="3"]').click()
                self.assertTrue(queue.is_enabled())
                queue.click()
                self.assertEqual(self.driver.execute_script('return window.queued'), [{
                    "key": expected_key, "data": {"print_method": "screen_printing", "designs": [
                        {**designs[0], "print_areas": ["Back"]}, designs[1],
                    ]},
                }])

    def test_oversize_preselects_front_and_back_and_leaves_other_areas_unchecked(self):
        for areas, expected in ((["Back"], [True]), (["Front"], [True]),
                                (["Front-left Chest", "Back", "Front", "Front-right Chest"], [False, True, True, False]),
                                (["Front-left Chest"], [False]), (["Front-right Chest"], [False]),
                                (["Left Chest", "Right Chest", "Left Sleeve", "Right Side"], [False] * 4),
                                ([" front ", "BACK"], [True, True])):
            with self.subTest(areas=areas):
                self.show_popup([{"tab_number": 1, "design_name": "Logo", "print_areas": areas}], key="oversize_emb_to_hdd")
                self.assertEqual([checkbox.is_selected() for checkbox in self.driver.find_elements(By.CSS_SELECTOR, 'input[data-emb-tab]')], expected)
                self.assertEqual(self.driver.find_element(By.XPATH, '//button[text()="Queue task"]').is_enabled(), any(expected))
                self.assertEqual(self.driver.execute_script('return window.queued'), [])

    def test_oversize_defaults_across_designs_can_be_adjusted_before_queueing(self):
        designs = [
            {"tab_number": 1, "design_name": "Logo", "print_areas": ["Front-left Chest", "Front", "Back"]},
            {"tab_number": 3, "design_name": "Crest", "print_areas": ["Front-right Chest", "Back"]},
            {"tab_number": 4, "design_name": "Sleeve", "print_areas": ["Left Sleeve"]},
        ]
        self.show_popup(designs, key="oversize_emb_to_hdd")
        checkboxes = self.driver.find_elements(By.CSS_SELECTOR, 'input[data-emb-tab]')
        self.assertEqual([checkbox.is_selected() for checkbox in checkboxes], [False, True, True, False, True, False])
        queue = self.driver.find_element(By.XPATH, '//button[text()="Queue task"]')
        self.assertTrue(queue.is_enabled())
        for index in (1, 2, 4):
            checkboxes[index].click()
        self.assertFalse(queue.is_enabled())
        checkboxes[0].click()
        checkboxes[4].click()
        self.assertTrue(queue.is_enabled())
        queue.click()
        self.assertEqual(self.driver.execute_script('return window.queued'), [{
            "key": "oversize_emb_to_hdd", "data": {"print_method": "hd_digital", "designs": [
                {**designs[0], "print_areas": ["Front-left Chest"]},
                {**designs[1], "print_areas": ["Back"]},
            ]},
        }])

    def load_print_method_fixture(self):
        url = (ROOT / 'tests/fixtures/all_tabs_crm.html').as_uri()
        self.driver.get(url)
        self.driver.execute_script(r"""
            const order = makeResource([['Front'], ['Front', 'Back']]);
            order.productionNotes = 'Keep these notes';
            order.designs.forEach((design, index) => {
              design.name = `Logo ${index + 1}`;
              design.printAreas.forEach(area => {
                area.printMethodDescription = 'Embroidery';
                area.printMethodId = 2;
              });
            });
            localStorage.setItem('all-tabs-fixture-resource', JSON.stringify(order));
        """)
        self.driver.refresh()
        return url

    def test_worker_saves_only_selected_print_methods_and_reuses_verified_changes(self):
        url = self.load_print_method_fixture()
        selections = [{"tab_number": 1, "design_name": "Logo 1", "print_areas": ["Front"]},
                      {"tab_number": 2, "design_name": "Logo 2", "print_areas": ["Back"]}]
        original = self.driver.execute_script('return resource;')
        with mock.patch.object(worker, '_login_to_crm_if_needed'), mock.patch.object(worker, '_publish_status'):
            for method, label, method_id in (('screen_printing', 'Screen Printing', 3), ('hd_digital', 'HD Digital', 1)):
                with self.subTest(method=method):
                    apply = lambda dry_run: worker._apply_embroidery_print_method(
                        self.driver, url, '1234567', selections, method, dry_run=dry_run, login_wait_seconds=0)
                    self.assertEqual(apply(True)['planned_area_count'], 2)
                    self.assertFalse(self.driver.execute_script('return orderScope.editMode;'))
                    result = apply(False)
                    self.assertTrue(result['verified'])
                    self.assertEqual(result['changed_area_count'], 2)
                    for tab, index in ((0, 0), (1, 1)):
                        original['designs'][tab]['printAreas'][index].update(
                            printMethodDescription=label, printMethodId=method_id)
                    self.assertEqual(self.driver.execute_script('return resource;'), original)
                    self.assertEqual(apply(False)['changed_area_count'], 0)
                    self.assertEqual(self.driver.execute_script('return saveCount;'), 0)

    def test_worker_rejects_a_save_that_only_changes_the_editor(self):
        url = self.load_print_method_fixture()
        self.driver.execute_script('orderScope.saveOrder = function() { this.editMode = false; renderNative(); };')
        selections = [{"tab_number": 2, "design_name": "Logo 2", "print_areas": ["Back"]}]
        with mock.patch.object(worker, '_login_to_crm_if_needed'), mock.patch.object(worker, '_publish_status'), \
             self.assertRaisesRegex(worker.CopyrightCancelError, 'Could not verify saved Screen Printing'):
            worker._apply_embroidery_print_method(
                self.driver, url, '1234567', selections, 'screen_printing', dry_run=False, login_wait_seconds=0)
        self.assertEqual(self.driver.execute_script('return resource.designs[1].printAreas[1].printMethodDescription;'),
                         'Embroidery')

    def test_oversize_replacement_preserves_rich_text_and_correct_pairing(self):
        designs = [{"tab_number": 1, "design_name": 'A & <Hat> $&', "print_areas": ["Back"]},
                   {"tab_number": 2, "design_name": "Crest", "print_areas": ["Front-left Chest"]}]
        for opening, closing in (("", ""), ('"', '"'), ("“", "”"), ("'", "'"), ("‘", "’")):
            with self.subTest(quotes=(opening, closing)):
                self.driver.get('about:blank')
                self.driver.execute_script('''
                    document.body.innerHTML = '<div contenteditable="true"><p></p><a href="https://example.com">Keep link</a></div>';
                    document.querySelector('p').innerHTML = arguments[0];
                ''', f'We have updated the <b>[PR</b><i>INT]</i> for {opening}<b>[DESIGN]</b>{closing}, from embroidery to ink printing instead.')
                replacement = oversize_emb.print_design_text(designs, design_quotes=(opening, closing))
                self.assertEqual(replacement, f'back print for {opening}A & <Hat> $&{closing} and the front-left chest print for {opening}Crest{closing}')
                self.assertEqual(oversize_emb.replace_print_design_placeholder(self.driver, replacement), 1)
                self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, '[contenteditable]').text,
                                 f"We have updated the {replacement}, from embroidery to ink printing instead.\nKeep link")
                self.assertEqual(self.driver.find_element(By.TAG_NAME, 'a').get_attribute('href'), 'https://example.com/')
                self.assertFalse(self.driver.find_elements(By.TAG_NAME, 'hat'))

    def test_single_proof_tab_is_scanned_and_selected_automatically(self):
        self.driver.get('about:blank')
        source = (ROOT / 'crm-order-dark-mode-extension/content.js').read_text(encoding='utf-8')
        choices = source[source.index('const REACHOUT_ORDER_AUTOMATIONS'):source.index('const STOCK_ISSUE_AUTOMATIONS')]
        helpers = source[source.index('function stockIssueCleanText'):source.index('const EXTRA_PRINT_AREAS')]
        scan_and_popup = source[source.index('function readComplicatedEmbMethods'):source.index('function createOrderProcessMenuControl')]
        reader = READER
        bridge = (ROOT / 'crm-order-dark-mode-extension/emb-design-bridge.js').read_text(encoding='utf-8')
        self.driver.execute_script('''
          document.body.innerHTML = '<button>1 - QTY: 12 View Proofs</button><p>Design Name: Omc | admin</p>';
          const designs = [{printAreas: [{description: 'Back', printMethodDescription: 'HD Digital'}]}];
          const scope = {copyOrder() {}, order: {getResource: () => ({id: '1234567', designs})}};
          window.angular = {element: () => ({scope: () => scope})};
          window.queued = [];
          window.queueManualOrderAutomation = (...args) => window.queued.push({key: args[0].key, data: args[4]});
        ''' + reader + bridge + choices + helpers + scan_and_popup + '''
          showOrderAutomationConfirmation(REACHOUT_ORDER_AUTOMATIONS[0], null, null);
        ''')
        checkbox = WebDriverWait(self.driver, 10).until(lambda d: d.find_elements(By.CSS_SELECTOR, 'input[data-emb-tab]'))[0]
        self.assertTrue(checkbox.is_selected())
        self.assertTrue(self.driver.find_element(By.XPATH, '//button[text()="Yes"]').is_enabled())
        no = self.driver.find_element(By.XPATH, '//button[text()="No"]')
        self.assertTrue(no.is_enabled())
        no.click()
        self.assertEqual(self.driver.execute_script('return window.queued'), [{
            "key": "complicated_emb_to_hdd", "data": {
                "designs": [{"tab_number": 1, "design_name": "Omc", "print_areas": ["Back"]}],
                "print_method": "hd_digital",
            },
        }])

    def test_rich_text_replacement_preserves_links_and_literal_names(self):
        self.driver.get('about:blank')
        self.driver.execute_script('''document.body.innerHTML = '<div contenteditable="true"><p>Review <b>[DE</b><i>SIGN]</i> and [DESIGN].</p><a href="https://example.com">Keep link</a></div>';''')
        name = 'A & <Hat> $& and B'
        self.assertEqual(complicated_emb.replace_design_placeholder(self.driver, name), 2)
        body = self.driver.find_element(By.CSS_SELECTOR, '[contenteditable]').text
        self.assertEqual(body.count(name), 2)
        self.assertEqual(self.driver.find_element(By.TAG_NAME, 'a').get_attribute('href'), 'https://example.com/')
        self.assertFalse(self.driver.find_elements(By.TAG_NAME, 'hat'))

    def test_loaded_embroidery_scans_and_worker_checks_preserve_the_active_tab(self):
        self.driver.get('about:blank')
        source = (ROOT / 'crm-order-dark-mode-extension/content.js').read_text(encoding='utf-8')
        helpers = source[source.index('function stockIssueCleanText'):source.index('const EXTRA_PRINT_AREAS')]
        scan = source[source.index('function readComplicatedEmbMethods'):source.index('function showOrderAutomationConfirmation')]
        bridge = (ROOT / 'crm-order-dark-mode-extension/emb-design-bridge.js').read_text(encoding='utf-8')
        self.driver.execute_script('''
          document.body.innerHTML = '<div id="main-header-design-tabs"><button aria-selected="false">1 - QTY: 1 Design Previews</button>'
            + '<button aria-selected="true">2 - QTY: 2 View Proofs</button></div>';
          window.scanResource = {id: '1234567', designs: [
            {name: 'Team Logo', printAreas: [{description: 'Back', printMethodDescription: 'HD Digital'}]},
            {name: 'Crest', printAreas: [{description: 'Front-left Chest', printMethodDescription: 'Embroidery'}]}
          ]};
          const scope = {copyOrder() {}, order: {getResource: () => scanResource}};
          window.angular = {element: () => ({scope: () => scope})};
        ''' + READER + bridge + helpers + scan + '''
          window.clickStockIssueDesignTab = () => {throw new Error('Unexpected tab click');};
          window.stockIssueDelay = () => {throw new Error('Unexpected fixed wait');};
          window.runLoadedScan = scanComplicatedEmbPrintDesigns;
        ''')
        result = self.driver.execute_async_script('''
          const done = arguments[0], started = performance.now();
          runLoadedScan(() => {}).then(designs => done({designs, milliseconds: performance.now() - started}),
            error => done({error: error.message}));
        ''')
        self.assertNotIn('error', result)
        self.assertEqual(result['designs'], [
            {'tab_number': 1, 'design_name': 'Team Logo', 'print_areas': ['Back']},
            {'tab_number': 2, 'design_name': 'Crest', 'print_areas': ['Front-left Chest']},
        ])
        self.assertLess(result['milliseconds'], 750)
        import crm_auto_splitter as splitter
        from unittest import mock
        with mock.patch.object(splitter, '_click_design_tab', side_effect=AssertionError('Unexpected tab click')):
            self.assertEqual(complicated_emb.resolve_print_designs(self.driver, result['designs']), result['designs'])
        self.assertIn('2 - QTY:', self.driver.find_element(By.CSS_SELECTOR, 'button[aria-selected="true"]').text)
        self.driver.execute_script("scanResource.designs[1].name = 'Changed';")
        with self.assertRaisesRegex(ValueError, 'Design Name changed'):
            complicated_emb.resolve_print_designs(self.driver, result['designs'])

    def test_method_reader_includes_other_and_mixed_methods(self):
        self.driver.get('about:blank')
        reader = READER
        rows = self.driver.execute_script('''
          const designs = ['Embroidery', 'HDD', 'EMB', '', 'Screen Printing', 'HD Digital'].map(method => ({printAreas: [{printMethodDescription: method}]}));
          designs.push({printAreas: [{printMethodDescription: 'Embroidery'}, {printMethodDescription: 'Screen Printing'}]});
          designs.push({crudAction: 'd', printAreas: [{printMethodDescription: 'Embroidery'}]});
          designs.push({printAreas: [{crudAction: 'd', printMethodDescription: 'Embroidery'}]});
          designs.push({printAreas: []});
          const scope = {copyOrder() {}, order: {getResource: () => ({id: '1234567', designs})}};
          window.angular = {element: () => ({scope: () => scope})};
        ''' + reader + '\nreturn readEmbDesignMethods();')
        self.assertEqual([row['tab_number'] for row in rows if row['eligible']], [1, 2, 3, 5, 6, 7])

    def test_area_reader_uses_crm_labels_and_ignores_deleted_areas(self):
        self.driver.get('about:blank')
        reader = READER
        rows = self.driver.execute_script('''
          const areas = [{description: ' Back '}, {printAreaDescription: 'Front-left Chest'},
                         {printArea: {description: 'Left Sleeve'}}, {printAreaTemplate: {description: 'Right Sleeve'}},
                         {fallback: 'Front'}, {description: 'Deleted', crudAction: 'd'}];
          for (const area of areas) area.printMethodDescription = 'HDD';
          const scope = {copyOrder() {}, order: {getResource: () => ({id: '1234567', designs: [{printAreas: areas}]})},
                         $parent: {setPrintAreaTemplateDescription: area => area.fallback}};
          window.angular = {element: () => ({scope: () => scope})};
        ''' + reader + '\nreturn readEmbDesignMethods();')
        self.assertEqual([area['description'] for area in rows[0]['print_areas']],
                         ['Back', 'Front-left Chest', 'Left Sleeve', 'Right Sleeve', 'Front'])

    def test_scan_and_worker_include_ink_and_mixed_methods(self):
        self.driver.get('about:blank')
        source = (ROOT / 'crm-order-dark-mode-extension/content.js').read_text(encoding='utf-8')
        helpers = source[source.index('function stockIssueCleanText'):source.index('const EXTRA_PRINT_AREAS')]
        scan = source[source.index('function readComplicatedEmbMethods'):source.index('function showOrderAutomationConfirmation')]
        reader = READER
        bridge = (ROOT / 'crm-order-dark-mode-extension/emb-design-bridge.js').read_text(encoding='utf-8')
        self.driver.execute_script('''
          document.body.innerHTML = '<div id="main-header-design-tabs"></div><p id="design-detail">Design Name: Hat 2 | admin</p>';
          for (let number = 1; number <= 3; number++) {
            const button = document.createElement('button');
            button.textContent = `${number} - QTY: 20 Design Previews`;
            button.setAttribute('aria-selected', String(number === 2));
            button.onclick = () => {
              for (const other of document.querySelectorAll('button')) other.setAttribute('aria-selected', 'false');
              button.setAttribute('aria-selected', 'true');
              document.getElementById('design-detail').textContent = `Design Name: Hat ${number} | admin`;
            };
            document.getElementById('main-header-design-tabs').append(button);
          }
          const designs = ['Embroidery', 'HDD', 'Embroidery'].map(method => ({printAreas: [{printMethodDescription: method}]}));
          for (const design of designs) design.printAreas[0].description = 'Back';
          designs[2].printAreas.push({description: 'Front-left Chest', printMethodDescription: 'Screen Printing'});
          const scope = {copyOrder() {}, order: {getResource: () => ({id: '1234567', designs})}};
          window.angular = {element: () => ({scope: () => scope})};
        ''' + reader + bridge + helpers + scan + '''
          window.scanResult = null;
          window.scanOversizeEmbDesigns = scanOversizeEmbDesigns;
          scanComplicatedEmbDesigns(() => {}).then(rows => window.scanResult = rows).catch(error => window.scanResult = {error: error.message});
        ''')
        rows = WebDriverWait(self.driver, 15).until(lambda d: d.execute_script('return window.scanResult'))
        self.assertEqual(rows, [{"tab_number": 1, "design_name": "Hat 1"}, {"tab_number": 2, "design_name": "Hat 2"},
                                {"tab_number": 3, "design_name": "Hat 3"}])
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, 'button[aria-selected="true"]').text, '2 - QTY: 20 Design Previews')
        # Changing a selected design to another ink method before the queued run
        # must still resolve the same tabs and names.
        self.driver.execute_script('''
          window.angular.element(document.body).scope().order.getResource().designs[1]
            .printAreas[0].printMethodDescription = 'Screen Printing';
        ''')
        self.assertEqual(complicated_emb.resolve_designs(self.driver, rows[1:]), rows[1:])
        self.driver.execute_script('''
          window.scanResult = null;
          scanOversizeEmbDesigns(() => {}).then(rows => window.scanResult = rows).catch(error => window.scanResult = {error: error.message});
        ''')
        oversize_rows = WebDriverWait(self.driver, 15).until(lambda d: d.execute_script('return window.scanResult'))
        self.assertEqual(oversize_rows, [
            {**rows[0], "print_areas": ["Back"]}, {**rows[1], "print_areas": ["Back"]},
            {**rows[2], "print_areas": ["Back", "Front-left Chest"]},
        ])
        self.assertEqual(oversize_emb.resolve_designs(self.driver, oversize_rows[1:]), oversize_rows[1:])
        self.assertEqual(complicated_emb.resolve_print_designs(self.driver, oversize_rows[1:]), oversize_rows[1:])
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, 'button[aria-selected="true"]').text, '3 - QTY: 20 Design Previews')


if __name__ == "__main__":
    unittest.main()
