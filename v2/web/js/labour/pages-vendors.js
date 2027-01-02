// Labour vendors (contractors): one list shared by every project.
// PM, QS and Accounts edit the general details; only Accounts edits tax, bank, Tally and status.
import { h, mount, GET, POST, PUT, run, icon, inr, modal, field, select, section, pageHead, listTable } from '../lib.js';

const woHref = (id) => '#/labour/work-orders/' + id;

export const vendorRoutes = [['/labour/vendors', vendorsPage]];

const TONE = { incomplete: 'warn', active: 'success', blocked: 'danger' };
const statusBadge = (v) => h('span', { class: 'badge ' + (TONE[v.status] || 'neutral') }, v.status_name);
const group = (label, kids, hint) => h('div', { class: 'field' }, h('span', null, label), kids, hint ? h('small', null, hint) : null);

async function vendorsPage() {
  const view = h('div');
  let data = await GET('/labour/vendors');
  const tag = () => data.vendors.forEach((v) => { v._gst = v.gst_registered ? 'GST registered' : 'Not registered'; });
  tag();
  let trade = '';
  const tradePick = () => {
    const names = [...new Set(data.vendors.flatMap((v) => v.trade_names))].sort();
    const sel = select([['', 'All trades']].concat(names.map((t) => [t, t])), trade, { 'aria-label': 'Trade', style: 'max-width:220px' });
    sel.addEventListener('change', () => { trade = sel.value; draw(); });
    return names.length > 1 ? h('div', { style: 'margin-bottom:10px;display:flex;gap:8px;align-items:center' }, h('span', { class: 'muted small' }, 'Trade'), sel) : null;
  };
  const draw = () => mount(view, 
    pageHead('Labour vendors', 'Labour contractors, shared by every project. A new vendor stays Incomplete until Accounts fills its tax and Tally details.',
      data.can.add ? h('button', { class: 'btn primary', onclick: () => vendorDialog(null) }, icon('plus', 16), 'Add a vendor') : null),
    tradePick(),
    listTable({
      columns: [
        { key: 'code', label: 'Code' },
        { key: 'name', label: 'Vendor', render: (v) => h('strong', null, v.name) },
        { key: 'contact_person', label: 'Contact', render: (v) => [v.contact_person || '', v.contact_person ? h('br') : null, h('span', { class: 'muted small' }, v.mobile)], csv: (v) => (v.contact_person || '') + ' ' + v.mobile },
        { key: 'trade_names', label: 'Trades', sortable: false, render: (v) => h('div', { class: 'chips' }, v.trade_names.map((t) => h('span', { class: 'chip' }, t))), csv: (v) => v.trade_names.join(' ') },
        { key: 'pan', label: 'PAN', render: (v) => v.pan || h('span', { class: 'muted' }, 'Not set') },
        { key: 'status', label: 'Status', render: (v) => [statusBadge(v), v.status === 'incomplete' && v.missing.length ? h('div', { class: 'muted small' }, 'Needs: ' + v.missing.join(', ')) : null], csv: (v) => v.status_name },
      ],
      rows: data.vendors.filter((v) => !trade || v.trade_names.includes(trade)), searchKeys: ['code', 'name', 'contact_person', 'mobile', 'pan'], csvName: 'labour-vendors', filterKey: 'labour-vendors',
      filters: [{ key: 'status', label: 'All statuses', options: data.statuses },
        { key: '_gst', label: 'GST: any', options: [['GST registered', 'GST registered'], ['Not registered', 'Not GST registered']] }],
      onRow: (v) => vendorDialog(v), empty: 'No labour vendors yet.',
    }));

  function vendorDialog(v) {
    const g = data.can.edit_general, a = data.can.edit_accounts && !!v;
    const input = (value, attrs, on) => h('input', Object.assign({ value: value == null ? '' : value, disabled: !on }, attrs || {}));
    const name = input(v && v.name, { maxlength: 200 }, g), contact = input(v && v.contact_person, { maxlength: 120 }, g);
    const mobile = input(v && v.mobile, { inputmode: 'tel', maxlength: 16 }, g), address = h('textarea', { rows: 2, maxlength: 500, disabled: !g }, v ? v.address || '' : '');
    const trades = new Set(v ? v.trades : []);
    const tradeBoxes = data.trades.map(([id, label]) => h('label', { class: 'inline-check' },
      h('input', { type: 'checkbox', checked: trades.has(id), disabled: !g, onchange: (e) => { e.target.checked ? trades.add(id) : trades.delete(id); } }), ' ' + label));
    const tradeList = h('div', { class: 'chips' }, tradeBoxes);
    const newTrade = h('input', { maxlength: 80, placeholder: 'A trade not in the list', style: 'max-width:240px' });
    const addTrade = h('button', { class: 'btn sm', type: 'button' }, icon('plus', 14), 'Add trade');
    addTrade.onclick = () => run(addTrade, async () => {
      if (!newTrade.value.trim()) throw new Error('Type the name of the trade');
      const t = await POST('/labour/work-head-names', { name: newTrade.value });
      if (!data.trades.some(([id]) => id === t.id)) {
        data.trades.push([t.id, t.name]);
        tradeList.append(h('label', { class: 'inline-check' }, h('input', { type: 'checkbox', checked: true, onchange: (e) => { e.target.checked ? trades.add(t.id) : trades.delete(t.id); } }), ' ' + t.name));
      }
      trades.add(t.id); newTrade.value = '';
    });
    const body = [h('div', { class: 'form-grid' }, field('Vendor name', name, { required: true }), field('Contact person', contact), field('Mobile', mobile, { required: true })),
      field('Address', address), group('Trades', [tradeList, g ? h('div', { style: 'display:flex;gap:8px;align-items:center;margin-top:8px;flex-wrap:wrap' }, newTrade, addTrade) : null])];
    const links = h('div');
    if (v) GET('/labour/vendors/' + v.id).then((d) => {          // what this vendor is tied to: its work orders and, through them, the projects
      const wos = d.work_orders || [];
      mount(links, h('h4', { style: 'margin:18px 0 8px' }, 'Work orders (' + wos.length + ')'),
        wos.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, wos.map((w) => h('tr', { style: 'cursor:pointer', onclick: () => { m.close(); location.hash = woHref(w.id); } },
          h('td', null, h('strong', null, w.number || 'Draft')), h('td', null, w.project_code), h('td', null, w.work_head), h('td', { class: 'num' }, w.value == null ? '' : inr(w.value)), h('td', null, w.status_name))))))
          : h('p', { class: 'muted' }, 'No work orders yet.'),
        h('h4', { style: 'margin:18px 0 8px' }, 'Projects'), (d.sites || []).length ? h('div', { class: 'chips' }, d.sites.map((s) => h('span', { class: 'chip' }, s.code))) : h('p', { class: 'muted' }, 'Not working on any project yet.'),
        h('h4', { style: 'margin:18px 0 8px' }, 'Payments (' + (d.payments || []).length + ')'),
        (d.payments || []).length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, d.payments.map((a) => h('tr', null, h('td', null, h('strong', null, a.reference)), h('td', null, a.number),
          h('td', { class: 'num' }, inr(a.paid_amount == null ? a.amount : a.paid_amount)), h('td', null, a.status === 'paid' ? 'Paid ' + a.pay_date : 'Approved, to be paid'))))))
          : h('p', { class: 'muted' }, 'No payments to this vendor yet.'));
    }).catch(() => {});
    let acc = null;
    if (v) {
      const pan = input(v.pan, { maxlength: 10, placeholder: 'ABCDE1234F' }, a), tds = input(v.tds_rate, { type: 'number', min: 0, max: 100, step: 'any' }, a);
      const gstOn = h('input', { type: 'checkbox', checked: v.gst_registered, disabled: !a });
      const gstin = input(v.gstin, { maxlength: 15 }, a), gstRate = input(v.gst_rate, { type: 'number', min: 0, max: 100, step: 'any' }, a);
      const ledger = input(v.tally_ledger_name, { maxlength: 200 }, a), status = select(data.statuses, v.status, { disabled: !a });
      const syncGst = () => { gstin.disabled = gstRate.disabled = !a || !gstOn.checked; }; gstOn.onchange = syncGst; syncGst();
      acc = { pan, tds, gstOn, gstin, gstRate, ledger, status };
      body.push(h('h4', { style: 'margin:18px 0 8px' }, 'Tax and Tally (Accounts)'),
        a ? null : h('p', { class: 'muted' }, 'Only Accounts can change these.'),
        h('div', { class: 'form-grid' }, field('PAN', pan), field('TDS rate (%)', tds, { hint: 'Applied on every bill of this vendor.' }),
          group('GST', h('label', { class: 'inline-check' }, gstOn, ' GST registered')), field('GSTIN', gstin), field('GST rate (%)', gstRate),
          field('Tally ledger name', ledger, { hint: 'Exactly as in Tally. Used to match imported payments.' }), field('Status', status)));
      if ('bank_account_no' in v) {        // sent only to Accounts and the Managing Partner
        const bank = { name: input(v.bank_account_name, { maxlength: 120 }, a), no: input(v.bank_account_no, { inputmode: 'numeric', maxlength: 24 }, a),
          ifsc: input(v.bank_ifsc, { maxlength: 11 }, a), bank: input(v.bank_name, { maxlength: 120 }, a) };
        acc.bank = bank;
        body.push(h('h4', { style: 'margin:18px 0 8px' }, 'Bank account'),
          h('div', { class: 'form-grid' }, field('Account holder', bank.name), field('Account number', bank.no), field('IFSC', bank.ifsc), field('Bank', bank.bank)));
      }
    } else {
      body.push(h('p', { class: 'muted' }, 'Accounts is told about the new vendor and fills its PAN, TDS rate, bank and Tally details.'));
    }
    const save = h('button', { class: 'btn primary' }, v ? 'Save' : 'Add vendor');
    body.push(links);
    const m = modal({ title: v ? v.code + ' · ' + v.name : 'Add a labour vendor', wide: true, body: h('div', null, body),
      actions: [h('button', { class: 'btn', onclick: () => m.close() }, g || a ? 'Cancel' : 'Close'), g || a ? save : null] });
    save.onclick = () => run(save, async () => {
      const out = {};
      if (g) Object.assign(out, { name: name.value, contact_person: contact.value, mobile: mobile.value, address: address.value, trades: [...trades] });
      if (a) {
        Object.assign(out, { pan: acc.pan.value, tds_rate: acc.tds.value, gst_registered: acc.gstOn.checked, gstin: acc.gstin.value, gst_rate: acc.gstRate.value,
          tally_ledger_name: acc.ledger.value, status: acc.status.value });
        if (acc.bank) Object.assign(out, { bank_account_name: acc.bank.name.value, bank_account_no: acc.bank.no.value, bank_ifsc: acc.bank.ifsc.value, bank_name: acc.bank.bank.value });
      }
      v ? await PUT('/labour/vendors/' + v.id, out) : await POST('/labour/vendors', out);
      data = await GET('/labour/vendors'); tag(); m.close(); draw();
    }, 'Saved');
  }
  draw();
  return view;
}
