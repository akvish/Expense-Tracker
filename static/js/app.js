(() => {
  const initialStateEl = document.getElementById('initial-state');
  if (!initialStateEl) return;

  const state = {
    ...JSON.parse(initialStateEl.textContent),
    activeTab: 'expenses',
    trendMode: 'daily',
    editingExpenseId: null,
    editingCategoryId: null,
    editingCardId: null,
    parsedPdfTransactions: [],
    parsedPdfCardId: null,
  };

  // Theme initialization
  const savedTheme = localStorage.getItem('ledgerflow-theme');
  if (savedTheme === 'dark') {
    document.documentElement.setAttribute('data-theme', 'dark');
  }

  function getCsrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  function fmtMoney(value) {
    const num = Number(value || 0);
    const sym = state.settings.currency_symbol || '$';
    const decimals = state.settings.currency_code === 'JPY' ? 0 : 2;
    const absStr = Math.abs(num).toLocaleString(undefined, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
    return num < 0 ? `-${sym}${absStr}` : `${sym}${absStr}`;
  }

  function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  let toastTimer = null;
  function showToast(msg) {
    const toast = document.getElementById('toast');
    toast.textContent = msg;
    toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('show'), 2600);
  }

  async function apiFetch(url, options = {}) {
    const headers = {
      'Content-Type': 'application/json',
      'X-CSRFToken': getCsrfToken(),
      ...(options.headers || {}),
    };
    const res = await fetch(url, { ...options, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw data;
    }
    return data;
  }

  function buildQueryString() {
    const params = new URLSearchParams();
    if (state.filters.month) params.set('month', state.filters.month);
    if (state.filters.basis) params.set('basis', state.filters.basis);
    if (state.filters.credit_card) params.set('credit_card', state.filters.credit_card);
    if (state.filters.category) params.set('category', state.filters.category);
    if (state.filters.payment_method) params.set('payment_method', state.filters.payment_method);
    if (state.filters.q) params.set('q', state.filters.q);
    if (state.filters.recurring) params.set('recurring', state.filters.recurring);
    return params.toString();
  }

  async function refreshExpensesAndSummary() {
    const qs = buildQueryString();
    const data = await apiFetch(`/api/expenses/?${qs}`, { method: 'GET' });
    state.expenses = data.expenses;
    state.summary = data.summary;
    state.credit_cards = data.credit_cards || data.summary.cards_summary || [];
    state.filters = data.filters;
    syncUrlAndExport();
    renderAll();
  }

  function syncUrlAndExport() {
    const qs = buildQueryString();
    const exportLink = document.getElementById('export-csv-btn');
    if (exportLink) exportLink.href = `/export/csv/?${qs}`;
    const hash = state.activeTab !== 'expenses' ? `#${state.activeTab}` : '';
    const newUrl = (qs ? `${window.location.pathname}?${qs}` : window.location.pathname) + hash;
    window.history.replaceState(null, '', newUrl);
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll('[data-tab]').forEach(btn => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
    });
    document.querySelectorAll('.tab-panel').forEach(panel => {
      panel.classList.toggle('active', panel.id === `tab-${tabName}`);
    });
    syncUrlAndExport();
  }

  function renderKpis() {
    const s = state.summary;
    const isAllTime = state.filters.month === 'all';
    const isCycle = state.filters.basis === 'cycle';
    const selectedCard = state.filters.credit_card
      ? (state.credit_cards || []).find(c => String(c.id) === String(state.filters.credit_card))
      : null;

    document.getElementById('kpi-total-label').textContent = selectedCard
      ? `${selectedCard.name} Bill`
      : 'Monthly Spend';
    document.getElementById('trend-title').textContent = selectedCard
      ? `Spending Trend — ${selectedCard.name}`
      : 'Spending Trend';
    document.getElementById('category-title').textContent = selectedCard
      ? `Category Breakdown — ${selectedCard.name}`
      : 'Category Breakdown';
    document.getElementById('ledger-title').textContent = selectedCard
      ? `Expense Ledger — ${selectedCard.name}`
      : 'Expense Ledger';

    document.getElementById('kpi-total').textContent = fmtMoney(s.total_spent);

    const changeEl = document.getElementById('kpi-change');
    const basisPill = isAllTime
      ? `<span class="pill pill-neutral">All-time</span>`
      : `<span class="pill pill-neutral">${isCycle ? 'Billing Cycle' : 'Calendar Month'}</span>`;

    if (isAllTime) {
      changeEl.innerHTML = basisPill;
    } else if (s.month_change_pct === null) {
      changeEl.innerHTML = `${basisPill} <span>No prior period data</span>`;
    } else {
      const sign = s.month_change_pct > 0 ? '+' : '';
      const cls = s.month_change_pct > 5 ? 'pill-rose' : s.month_change_pct < 0 ? 'pill-emerald' : 'pill-neutral';
      changeEl.innerHTML = `${basisPill} <span class="pill ${cls}">${sign}${s.month_change_pct}% vs prev</span>`;
    }

    const cardLabelEl = document.getElementById('kpi-card-label');
    const cardTotalEl = document.getElementById('kpi-card-total');
    const cardMetaEl = document.getElementById('kpi-card-meta');

    if (selectedCard) {
      cardLabelEl.textContent = isAllTime ? 'Card Cycle Config' : 'Billing Cycle & Due';
      if (isAllTime) {
        cardTotalEl.textContent = `Day ${selectedCard.billing_cycle_start_day}`;
        cardTotalEl.style.fontSize = '21px';
        cardMetaEl.textContent = `Cycle starts day ${selectedCard.billing_cycle_start_day} · Due day ${selectedCard.payment_due_day}`;
      } else if (isCycle) {
        cardTotalEl.textContent = selectedCard.payment_due_label;
        cardTotalEl.style.fontSize = '20px';
        const dueMsg = selectedCard.days_until_due === 0
          ? 'due today'
          : selectedCard.days_until_due > 0
            ? `due in ${selectedCard.days_until_due}d`
            : `closed ${Math.abs(selectedCard.days_until_due)}d ago`;
        cardMetaEl.textContent = `Cycle: ${selectedCard.cycle_label} (${dueMsg})`;
      } else {
        cardTotalEl.textContent = fmtMoney(selectedCard.cycle_spend);
        cardTotalEl.style.fontSize = '';
        cardMetaEl.textContent = `Statement cycle total (${selectedCard.cycle_label})`;
      }
    } else {
      cardLabelEl.textContent = 'Credit Card Cycles';
      cardTotalEl.style.fontSize = '';
      cardTotalEl.textContent = fmtMoney(s.card_cycle_total);
      if (!state.credit_cards || state.credit_cards.length === 0) {
        cardMetaEl.innerHTML = `No cards added yet (<button type="button" id="goto-cards-link" class="btn btn-ghost btn-sm" style="padding:0 4px; color:var(--accent);">Add card</button>)`;
        const link = document.getElementById('goto-cards-link');
        if (link) link.addEventListener('click', () => switchTab('cards'));
      } else if (s.next_payment_due) {
        const d = s.next_payment_due;
        const dueMsg = d.days_until_due === 0
          ? 'due today'
          : d.days_until_due > 0
            ? `in ${d.days_until_due}d`
            : `${Math.abs(d.days_until_due)}d ago`;
        cardMetaEl.textContent = `Next payment: ${d.name} (${d.payment_due_label}, ${dueMsg})`;
      } else {
        cardMetaEl.textContent = `${state.credit_cards.length} active cards`;
      }
    }

    document.getElementById('kpi-count').textContent = String(s.transaction_count);
    document.getElementById('kpi-avg').textContent = `Avg ${fmtMoney(s.avg_expense)} per entry`;

    const topNameEl = document.getElementById('kpi-top-cat');
    const topMetaEl = document.getElementById('kpi-top-cat-meta');
    if (s.top_category) {
      topNameEl.innerHTML = `<span class="dot" style="background:${escapeHtml(s.top_category.color)}; width:11px; height:11px;"></span> ${escapeHtml(s.top_category.name)}`;
      topMetaEl.textContent = `${fmtMoney(s.top_category.total)} (${s.top_category.pct}% of spend)`;
    } else {
      topNameEl.textContent = '—';
      topMetaEl.textContent = 'No expenses recorded yet';
    }

    const cycleNote = document.getElementById('cycle-window-note');
    if (s.active_cycle_info) {
      cycleNote.textContent = `${s.active_cycle_info.card_name} cycle: ${s.active_cycle_info.cycle_label} · Payment due ${s.active_cycle_info.payment_due_label}`;
    } else if (!isAllTime && isCycle && state.credit_cards.length > 0) {
      cycleNote.textContent = 'Credit card entries are grouped by each card\'s billing cycle for this month.';
    } else {
      cycleNote.textContent = '';
    }
  }

  function renderTrendChart() {
    const container = document.getElementById('trend-chart');
    const tooltip = document.getElementById('trend-tooltip');
    const items = state.trendMode === 'daily' ? state.summary.daily_trend : state.summary.monthly_trend;

    if (!items || items.length === 0 || items.every(i => i.total === 0)) {
      container.innerHTML = `<div class="empty-state">No spending data for this view yet.</div>`;
      return;
    }

    const width = 620;
    const height = 210;
    const padL = 48;
    const padR = 12;
    const padT = 16;
    const padB = 28;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;
    const maxVal = Math.max(...items.map(i => Math.abs(i.total)), 1);

    const barGap = items.length > 20 ? 3 : 10;
    const barW = Math.max(4, (plotW - barGap * (items.length - 1)) / items.length);

    let gridLines = '';
    for (let step = 0; step <= 3; step++) {
      const y = padT + (plotH * step) / 3;
      const val = maxVal * (1 - step / 3);
      gridLines += `
        <line x1="${padL}" y1="${y}" x2="${width - padR}" y2="${y}" stroke="var(--border)" stroke-dasharray="3 3" />
        <text x="${padL - 6}" y="${y + 4}" text-anchor="end" font-size="10" fill="var(--text-muted)">${escapeHtml(fmtMoney(val).replace(/\.00$/, ''))}</text>
      `;
    }

    const labelStep = items.length > 16 ? Math.ceil(items.length / 8) : 1;
    let bars = '';
    items.forEach((item, idx) => {
      const x = padL + idx * (barW + barGap);
      const absTotal = Math.abs(item.total);
      const barH = item.total !== 0 ? Math.max(3, (absTotal / maxVal) * plotH) : 0;
      const y = padT + plotH - barH;
      const fill = item.total < 0 ? 'var(--emerald)' : item.total > 0 ? 'var(--accent)' : 'var(--border)';

      bars += `
        <rect
          class="trend-bar"
          data-label="${escapeHtml(item.date || item.month || item.label)}"
          data-total="${item.total}"
          x="${x}" y="${barH > 0 ? y : padT + plotH - 2}"
          width="${barW}" height="${barH > 0 ? barH : 2}"
          rx="3" fill="${fill}" opacity="${barH > 0 ? '0.9' : '0.4'}"
          style="cursor:pointer;"
        />
      `;
      if (idx % labelStep === 0) {
        bars += `<text x="${x + barW / 2}" y="${height - 8}" text-anchor="middle" font-size="10" fill="var(--text-muted)">${escapeHtml(item.label)}</text>`;
      }
    });

    container.innerHTML = `
      <svg viewBox="0 0 ${width} ${height}" width="100%" height="220" preserveAspectRatio="none" role="img" aria-label="Spending trend chart">
        ${gridLines}
        ${bars}
      </svg>
    `;

    container.querySelectorAll('.trend-bar').forEach(bar => {
      bar.addEventListener('mouseenter', e => {
        const rect = container.getBoundingClientRect();
        const barRect = e.target.getBoundingClientRect();
        tooltip.textContent = `${bar.dataset.label}: ${fmtMoney(bar.dataset.total)}`;
        tooltip.style.left = `${barRect.left - rect.left + barRect.width / 2}px`;
        tooltip.style.top = `${barRect.top - rect.top}px`;
        tooltip.style.opacity = '1';
      });
      bar.addEventListener('mouseleave', () => {
        tooltip.style.opacity = '0';
      });
    });
  }

  function renderCategoryBreakdown() {
    const donutEl = document.getElementById('category-donut');
    const listEl = document.getElementById('category-breakdown-list');
    const breakdown = state.summary.category_breakdown || [];

    if (breakdown.length === 0) {
      donutEl.innerHTML = `
        <svg viewBox="0 0 140 140" width="140" height="140">
          <circle cx="70" cy="70" r="52" fill="none" stroke="var(--border)" stroke-width="18" />
          <text x="70" y="74" text-anchor="middle" font-size="12" fill="var(--text-muted)">No data</text>
        </svg>
      `;
      listEl.innerHTML = `<div class="empty-state" style="padding:20px;">Add expenses to see category splits.</div>`;
      return;
    }

    const positiveItems = breakdown.filter(c => c.total > 0);
    const total = positiveItems.reduce((acc, c) => acc + c.total, 0) || 1;
    const r = 52;
    const circumference = 2 * Math.PI * r;
    let offset = 0;

    const segments = positiveItems.map(cat => {
      const dash = (cat.total / total) * circumference;
      const seg = `<circle cx="70" cy="70" r="${r}" fill="none" stroke="${escapeHtml(cat.color)}" stroke-width="18" stroke-dasharray="${dash} ${circumference - dash}" stroke-dashoffset="${-offset}" />`;
      offset += dash;
      return seg;
    }).join('');

    donutEl.innerHTML = `
      <svg viewBox="0 0 140 140" width="140" height="140" role="img" aria-label="Category spending donut chart">
        <g transform="rotate(-90 70 70)">${segments}</g>
        <text x="70" y="67" text-anchor="middle" font-size="11" fill="var(--text-muted)">Categories</text>
        <text x="70" y="84" text-anchor="middle" font-size="15" font-weight="700" fill="var(--text)">${breakdown.length}</text>
      </svg>
    `;

    listEl.innerHTML = breakdown.map(cat => {
      const selected = String(state.filters.category) === String(cat.id);
      return `
        <div class="cat-row ${selected ? 'selected' : ''}" data-category-id="${cat.id}" title="Click to filter by ${escapeHtml(cat.name)}">
          <div class="cat-row-top">
            <span class="cat-name-wrap">
              <span class="dot" style="background:${escapeHtml(cat.color)};"></span>
              <span>${escapeHtml(cat.name)}</span>
            </span>
            <span class="tabular-nums">${fmtMoney(cat.total)} <span style="color:var(--text-muted); font-weight:400;">(${cat.pct}%)</span></span>
          </div>
        </div>
      `;
    }).join('');

    listEl.querySelectorAll('.cat-row').forEach(row => {
      row.addEventListener('click', () => {
        const cid = row.dataset.categoryId;
        state.filters.category = String(state.filters.category) === cid ? '' : cid;
        document.getElementById('filter-category').value = state.filters.category;
        refreshExpensesAndSummary();
      });
    });
  }

  function renderDropdowns() {
    [
      { id: 'quick-category', includeAll: false, items: state.categories, allLabel: '' },
      { id: 'modal-category', includeAll: false, items: state.categories, allLabel: '' },
      { id: 'pdf-default-category', includeAll: false, items: state.categories, allLabel: '' },
      { id: 'filter-category', includeAll: true, items: state.categories, allLabel: 'All Categories' },
      { id: 'quick-card', includeAll: true, items: state.credit_cards, allLabel: 'No Card' },
      { id: 'modal-card', includeAll: true, items: state.credit_cards, allLabel: 'No Card (Use Calendar Month)' },
      { id: 'pdf-card', includeAll: true, items: state.credit_cards, allLabel: 'No Card (Assign Later)' },
      { id: 'top-card-select', includeAll: true, items: state.credit_cards, allLabel: 'All Cards & Expenses' },
      { id: 'filter-card', includeAll: true, items: state.credit_cards, allLabel: 'All Cards' },
    ].forEach(({ id, includeAll, items, allLabel }) => {
      const el = document.getElementById(id);
      if (!el) return;
      const currentVal = el.value;
      const options = [];
      if (includeAll) {
        options.push(`<option value="">${allLabel}</option>`);
      }
      (items || []).forEach(item => {
        const suffix = item.last_four ? ` (•••• ${item.last_four})` : '';
        options.push(`<option value="${item.id}">${escapeHtml(item.name)}${escapeHtml(suffix)}</option>`);
      });
      el.innerHTML = options.join('');
      if (currentVal && [...el.options].some(o => o.value === currentVal)) {
        el.value = currentVal;
      }
    });
    if (state.filters.category) {
      document.getElementById('filter-category').value = String(state.filters.category);
    }
    const cardStr = state.filters.credit_card ? String(state.filters.credit_card) : '';
    document.getElementById('filter-card').value = cardStr;
    document.getElementById('top-card-select').value = cardStr;
    document.getElementById('top-card-clear-btn').style.display = cardStr ? 'inline-flex' : 'none';
  }

  function renderExpensesTable() {
    const tbody = document.getElementById('expenses-tbody');
    const countBadge = document.getElementById('ledger-count');
    countBadge.textContent = `${state.expenses.length} shown`;

    if (state.expenses.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="6" class="empty-state">
            No expenses match your filters. Use the Quick Add bar above or click <strong>+ Add Expense</strong>.
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = state.expenses.map(exp => {
      const isRefund = Number(exp.amount) < 0;
      const recurringBadge = exp.is_recurring
        ? `<span class="pill pill-emerald" title="Recurring expense">Recurring</span>`
        : '';
      const refundBadge = isRefund
        ? `<span class="pill pill-emerald" title="Refund / credit">Refund</span>`
        : '';
      const notesHtml = exp.notes
        ? `<div class="expense-notes">${escapeHtml(exp.notes)}</div>`
        : '';
      const cardBadge = exp.credit_card_name
        ? `<span class="pill pill-neutral" style="margin-left:4px;"><span class="dot" style="background:${escapeHtml(exp.credit_card_color || '#4f46e5')};"></span>${escapeHtml(exp.credit_card_name)}</span>`
        : '';
      return `
        <tr>
          <td class="tabular-nums" style="white-space:nowrap;">${escapeHtml(exp.date)}</td>
          <td>
            <div style="font-weight:600; display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              <span>${escapeHtml(exp.title)}</span>
              ${refundBadge}
              ${recurringBadge}
            </div>
            ${notesHtml}
          </td>
          <td>
            <span class="pill pill-neutral">
              <span class="dot" style="background:${escapeHtml(exp.category_color)};"></span>
              ${escapeHtml(exp.category_name)}
            </span>
          </td>
          <td>${escapeHtml(exp.payment_method_label)}${cardBadge}</td>
          <td class="amount-cell tabular-nums" ${isRefund ? 'style="color:var(--emerald);"' : ''}>${fmtMoney(exp.amount)}</td>
          <td class="actions-cell">
            <button type="button" class="btn btn-ghost btn-sm edit-expense-btn" data-id="${exp.id}">Edit</button>
            <button type="button" class="btn btn-danger btn-sm delete-expense-btn" data-id="${exp.id}">Delete</button>
          </td>
        </tr>
      `;
    }).join('');

    tbody.querySelectorAll('.edit-expense-btn').forEach(btn => {
      btn.addEventListener('click', () => openExpenseModal(Number(btn.dataset.id)));
    });
    tbody.querySelectorAll('.delete-expense-btn').forEach(btn => {
      btn.addEventListener('click', () => handleDeleteExpense(Number(btn.dataset.id)));
    });
  }

  function renderCreditCardsGrid() {
    const grid = document.getElementById('cards-grid');
    const cards = state.credit_cards || [];

    if (cards.length === 0) {
      grid.innerHTML = `
        <article class="card empty-state" style="grid-column:1 / -1;">
          No credit cards configured yet. Add your first card above with its billing cycle start day and payment due day.
        </article>
      `;
      return;
    }

    grid.innerHTML = cards.map(card => {
      const dueClass = card.days_until_due < 0
        ? 'pill-neutral'
        : card.days_until_due <= 5
          ? 'pill-amber'
          : 'pill-emerald';
      const dueBadgeText = card.days_until_due === 0
        ? 'Due today'
        : card.days_until_due > 0
          ? `Due in ${card.days_until_due}d`
          : `Closed ${Math.abs(card.days_until_due)}d ago`;

      return `
        <article class="card cc-card" style="border-top-color:${escapeHtml(card.color)};">
          <div class="cc-card-head">
            <div>
              <div style="font-size:16px; font-weight:700;">${escapeHtml(card.name)}</div>
              <div style="font-size:12px; color:var(--text-muted);">
                ${card.last_four ? `•••• ${escapeHtml(card.last_four)} · ` : ''}Cycle starts day ${card.billing_cycle_start_day} · Due day ${card.payment_due_day}
              </div>
              ${card.has_statement_password ? '<span class="pill pill-emerald" style="margin-top:4px;">PDF Password Saved</span>' : ''}
            </div>
            <div style="text-align:right;">
              <div class="tabular-nums" style="font-size:19px; font-weight:700;">${fmtMoney(card.cycle_spend)}</div>
              <div style="font-size:11px; color:var(--text-muted);">${card.cycle_tx_count} entries</div>
            </div>
          </div>

          <div class="cc-meta-grid">
            <div>
              <div class="cc-meta-label">Billing Cycle</div>
              <div style="font-weight:600;">${escapeHtml(card.cycle_label)}</div>
            </div>
            <div>
              <div class="cc-meta-label">Payment Due</div>
              <div style="font-weight:600;">${escapeHtml(card.payment_due_label)}</div>
              <span class="pill ${dueClass}" style="margin-top:3px;">${dueBadgeText}</span>
            </div>
          </div>

          <div class="cc-card-actions">
            <button type="button" class="btn btn-sm view-card-expenses-btn" data-id="${card.id}">View Cycle Spend</button>
            <div style="display:flex; gap:4px;">
              <button type="button" class="btn btn-ghost btn-sm edit-card-btn" data-id="${card.id}">Edit</button>
              <button type="button" class="btn btn-danger btn-sm del-card-btn" data-id="${card.id}">Delete</button>
            </div>
          </div>
        </article>
      `;
    }).join('');

    grid.querySelectorAll('.view-card-expenses-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        state.filters.credit_card = btn.dataset.id;
        state.filters.basis = 'cycle';
        if (state.filters.month === 'all') {
          state.filters.month = state.today.slice(0, 7);
        }
        switchTab('expenses');
        refreshExpensesAndSummary();
      });
    });

    grid.querySelectorAll('.edit-card-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const card = state.credit_cards.find(c => c.id === Number(btn.dataset.id));
        if (!card) return;
        state.editingCardId = card.id;
        document.getElementById('cc-form-title').textContent = `Edit ${card.name}`;
        document.getElementById('cc-name').value = card.name;
        document.getElementById('cc-last4').value = card.last_four || '';
        document.getElementById('cc-cycle-day').value = card.billing_cycle_start_day;
        document.getElementById('cc-due-day').value = card.payment_due_day;
        document.getElementById('cc-password').value = '';
        document.getElementById('cc-password').placeholder = card.has_statement_password
          ? 'Saved (leave blank to keep)'
          : 'PDF unlock password';
        document.getElementById('cc-clear-password').checked = false;
        document.getElementById('cc-clear-pw-row').style.display = card.has_statement_password ? 'block' : 'none';
        document.getElementById('cc-color').value = card.color;
        document.getElementById('cc-submit-btn').textContent = 'Update Card';
        document.getElementById('cc-cancel-btn').style.display = 'inline-flex';
        document.getElementById('cc-form-error').textContent = '';
      });
    });

    grid.querySelectorAll('.del-card-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const cid = Number(btn.dataset.id);
        const card = state.credit_cards.find(c => c.id === cid);
        if (!card || !window.confirm(`Delete credit card "${card.name}"? Linked expenses will remain saved.`)) return;
        try {
          await apiFetch(`/api/cards/${cid}/`, { method: 'DELETE' });
          if (String(state.filters.credit_card) === String(cid)) {
            state.filters.credit_card = '';
          }
          showToast('Credit card deleted');
          await refreshExpensesAndSummary();
        } catch (err) {
          showToast(err.error || 'Could not delete card');
        }
      });
    });
  }

  function resetCardForm() {
    state.editingCardId = null;
    document.getElementById('cc-form').reset();
    document.getElementById('cc-cycle-day').value = 15;
    document.getElementById('cc-due-day').value = 5;
    document.getElementById('cc-password').value = '';
    document.getElementById('cc-password').placeholder = 'PDF unlock password';
    document.getElementById('cc-clear-password').checked = false;
    document.getElementById('cc-clear-pw-row').style.display = 'none';
    document.getElementById('cc-color').value = '#4f46e5';
    document.getElementById('cc-form-title').textContent = 'Add Credit Card Billing Cycle';
    document.getElementById('cc-submit-btn').textContent = 'Add Card';
    document.getElementById('cc-cancel-btn').style.display = 'none';
    document.getElementById('cc-form-error').textContent = '';
  }

  function renderAll() {
    renderDropdowns();
    renderKpis();
    renderTrendChart();
    renderCategoryBreakdown();
    renderExpensesTable();
    renderCreditCardsGrid();
    syncMonthControls();
  }

  function syncMonthControls() {
    const monthInput = document.getElementById('month-picker');
    const allBtn = document.getElementById('all-time-btn');
    if (state.filters.month === 'all') {
      allBtn.classList.add('btn-active');
    } else {
      allBtn.classList.remove('btn-active');
      monthInput.value = state.filters.month;
    }
    document.querySelectorAll('[data-basis]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.basis === state.filters.basis);
    });
  }

  // Expense Modal
  function openExpenseModal(expenseId = null) {
    state.editingExpenseId = expenseId;
    const modal = document.getElementById('expense-modal');
    const titleEl = document.getElementById('expense-modal-title');
    const errEl = document.getElementById('expense-modal-error');
    errEl.textContent = '';

    if (expenseId) {
      const exp = state.expenses.find(e => e.id === expenseId);
      if (!exp) return;
      titleEl.textContent = 'Edit Expense';
      document.getElementById('modal-title').value = exp.title;
      document.getElementById('modal-amount').value = exp.amount;
      document.getElementById('modal-category').value = String(exp.category_id);
      document.getElementById('modal-date').value = exp.date;
      document.getElementById('modal-payment').value = exp.payment_method;
      document.getElementById('modal-card').value = exp.credit_card_id ? String(exp.credit_card_id) : '';
      document.getElementById('modal-notes').value = exp.notes || '';
      document.getElementById('modal-recurring').checked = Boolean(exp.is_recurring);
    } else {
      titleEl.textContent = 'Add Expense';
      document.getElementById('expense-modal-form').reset();
      document.getElementById('modal-date').value = state.today;
      document.getElementById('modal-card').value = state.filters.credit_card ? String(state.filters.credit_card) : '';
    }
    modal.classList.add('open');
  }

  function closeModal(id) {
    document.getElementById(id).classList.remove('open');
  }

  async function handleDeleteExpense(expenseId) {
    const exp = state.expenses.find(e => e.id === expenseId);
    if (!exp) return;
    if (!window.confirm(`Delete "${exp.title}" (${fmtMoney(exp.amount)})?`)) return;
    try {
      await apiFetch(`/api/expenses/${expenseId}/`, { method: 'DELETE' });
      showToast('Expense deleted');
      await refreshExpensesAndSummary();
    } catch (err) {
      showToast(err.error || 'Could not delete expense');
    }
  }

  // Category Manager
  function renderCategoryManager() {
    const list = document.getElementById('cat-manager-list');
    list.innerHTML = state.categories.map(cat => `
      <div class="cat-manager-item">
        <div style="display:flex; align-items:center; gap:8px;">
          <span class="dot" style="background:${escapeHtml(cat.color)}; width:12px; height:12px;"></span>
          <div style="font-weight:600;">${escapeHtml(cat.name)}</div>
        </div>
        <div style="display:flex; gap:4px;">
          <button type="button" class="btn btn-ghost btn-sm edit-cat-btn" data-id="${cat.id}">Edit</button>
          <button type="button" class="btn btn-danger btn-sm del-cat-btn" data-id="${cat.id}">Delete</button>
        </div>
      </div>
    `).join('');

    list.querySelectorAll('.edit-cat-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const cat = state.categories.find(c => c.id === Number(btn.dataset.id));
        if (!cat) return;
        state.editingCategoryId = cat.id;
        document.getElementById('cat-name').value = cat.name;
        document.getElementById('cat-color').value = cat.color;
        document.getElementById('cat-submit-btn').textContent = 'Update Category';
        document.getElementById('cat-cancel-edit-btn').style.display = 'inline-flex';
      });
    });

    list.querySelectorAll('.del-cat-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const cid = Number(btn.dataset.id);
        try {
          await apiFetch(`/api/categories/${cid}/`, { method: 'DELETE' });
          state.categories = state.categories.filter(c => c.id !== cid);
          renderCategoryManager();
          renderAll();
          showToast('Category deleted');
        } catch (err) {
          document.getElementById('cat-modal-error').textContent = err.error || 'Cannot delete category.';
        }
      });
    });
  }

  function resetCategoryForm() {
    state.editingCategoryId = null;
    document.getElementById('cat-form').reset();
    document.getElementById('cat-color').value = '#6366f1';
    document.getElementById('cat-submit-btn').textContent = 'Add Category';
    document.getElementById('cat-cancel-edit-btn').style.display = 'none';
    document.getElementById('cat-modal-error').textContent = '';
  }

  // Event wiring
  document.querySelectorAll('[data-tab]').forEach(btn => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll('[data-basis]').forEach(btn => {
    btn.addEventListener('click', () => {
      state.filters.basis = btn.dataset.basis;
      if (state.filters.month === 'all') {
        state.filters.month = state.today.slice(0, 7);
      }
      refreshExpensesAndSummary();
    });
  });

  document.getElementById('quick-card').addEventListener('change', e => {
    if (e.target.value) document.getElementById('quick-payment').value = 'card';
  });
  document.getElementById('modal-card').addEventListener('change', e => {
    if (e.target.value) document.getElementById('modal-payment').value = 'card';
  });

  document.getElementById('quick-add-form').addEventListener('submit', async e => {
    e.preventDefault();
    const cardVal = document.getElementById('quick-card').value;
    const payload = {
      title: document.getElementById('quick-title').value,
      amount: document.getElementById('quick-amount').value,
      category_id: document.getElementById('quick-category').value,
      credit_card_id: cardVal || null,
      date: document.getElementById('quick-date').value,
      payment_method: document.getElementById('quick-payment').value,
    };
    try {
      await apiFetch('/api/expenses/', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      document.getElementById('quick-title').value = '';
      document.getElementById('quick-amount').value = '';
      showToast('Expense saved to PostgreSQL');
      await refreshExpensesAndSummary();
    } catch (err) {
      const msg = err.errors ? Object.values(err.errors)[0] : (err.error || 'Could not save expense');
      showToast(msg);
    }
  });

  document.getElementById('expense-modal-form').addEventListener('submit', async e => {
    e.preventDefault();
    const errEl = document.getElementById('expense-modal-error');
    errEl.textContent = '';
    const cardVal = document.getElementById('modal-card').value;
    const payload = {
      title: document.getElementById('modal-title').value,
      amount: document.getElementById('modal-amount').value,
      category_id: document.getElementById('modal-category').value,
      credit_card_id: cardVal || null,
      date: document.getElementById('modal-date').value,
      payment_method: document.getElementById('modal-payment').value,
      notes: document.getElementById('modal-notes').value,
      is_recurring: document.getElementById('modal-recurring').checked,
    };
    try {
      if (state.editingExpenseId) {
        await apiFetch(`/api/expenses/${state.editingExpenseId}/`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        });
        showToast('Expense updated');
      } else {
        await apiFetch('/api/expenses/', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        showToast('Expense added');
      }
      closeModal('expense-modal');
      await refreshExpensesAndSummary();
    } catch (err) {
      errEl.textContent = err.errors ? Object.values(err.errors).join(' ') : (err.error || 'Validation error');
    }
  });

  document.getElementById('cc-form').addEventListener('submit', async e => {
    e.preventDefault();
    const errEl = document.getElementById('cc-form-error');
    errEl.textContent = '';
    const payload = {
      name: document.getElementById('cc-name').value,
      last_four: document.getElementById('cc-last4').value,
      billing_cycle_start_day: document.getElementById('cc-cycle-day').value,
      payment_due_day: document.getElementById('cc-due-day').value,
      statement_password: document.getElementById('cc-password').value,
      clear_statement_password: document.getElementById('cc-clear-password').checked,
      color: document.getElementById('cc-color').value,
    };
    const monthParam = state.filters.month ? `?month=${encodeURIComponent(state.filters.month)}` : '';
    try {
      if (state.editingCardId) {
        await apiFetch(`/api/cards/${state.editingCardId}/${monthParam}`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        });
        showToast('Credit card updated');
      } else {
        await apiFetch(`/api/cards/${monthParam}`, {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        showToast('Credit card added');
      }
      resetCardForm();
      await refreshExpensesAndSummary();
    } catch (err) {
      errEl.textContent = err.errors ? Object.values(err.errors).join(' ') : (err.error || 'Could not save card');
    }
  });
  document.getElementById('cc-cancel-btn').addEventListener('click', resetCardForm);

  document.getElementById('cat-form').addEventListener('submit', async e => {
    e.preventDefault();
    const errEl = document.getElementById('cat-modal-error');
    errEl.textContent = '';
    const payload = {
      name: document.getElementById('cat-name').value,
      color: document.getElementById('cat-color').value,
    };
    try {
      if (state.editingCategoryId) {
        const res = await apiFetch(`/api/categories/${state.editingCategoryId}/`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        });
        state.categories = state.categories.map(c => (c.id === res.category.id ? res.category : c));
        showToast('Category updated');
      } else {
        const res = await apiFetch('/api/categories/', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        state.categories.push(res.category);
        state.categories.sort((a, b) => a.name.localeCompare(b.name));
        showToast('Category created');
      }
      resetCategoryForm();
      renderCategoryManager();
      await refreshExpensesAndSummary();
    } catch (err) {
      errEl.textContent = err.errors ? Object.values(err.errors).join(' ') : (err.error || 'Could not save category');
    }
  });

  document.getElementById('settings-form').addEventListener('submit', async e => {
    e.preventDefault();
    const errEl = document.getElementById('settings-modal-error');
    errEl.textContent = '';
    const selectEl = document.getElementById('settings-currency');
    const selectedOpt = state.currency_options.find(o => o.code === selectEl.value);
    const payload = {
      currency_code: selectEl.value,
      currency_symbol: selectedOpt ? selectedOpt.symbol : '$',
    };
    try {
      const res = await apiFetch('/api/settings/', {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      state.settings = res.settings;
      closeModal('settings-modal');
      showToast('Currency saved');
      await refreshExpensesAndSummary();
    } catch (err) {
      errEl.textContent = err.errors ? Object.values(err.errors).join(' ') : (err.error || 'Could not save currency');
    }
  });

  // Filters & navigation
  document.getElementById('month-picker').addEventListener('change', e => {
    if (e.target.value) {
      state.filters.month = e.target.value;
      refreshExpensesAndSummary();
    }
  });

  document.getElementById('all-time-btn').addEventListener('click', () => {
    state.filters.month = state.filters.month === 'all' ? state.today.slice(0, 7) : 'all';
    refreshExpensesAndSummary();
  });

  document.getElementById('filter-category').addEventListener('change', e => {
    state.filters.category = e.target.value;
    refreshExpensesAndSummary();
  });

  document.getElementById('filter-card').addEventListener('change', e => {
    state.filters.credit_card = e.target.value;
    refreshExpensesAndSummary();
  });

  document.getElementById('top-card-select').addEventListener('change', e => {
    state.filters.credit_card = e.target.value;
    if (e.target.value && state.activeTab !== 'expenses') {
      switchTab('expenses');
    }
    refreshExpensesAndSummary();
  });

  document.getElementById('top-card-clear-btn').addEventListener('click', () => {
    state.filters.credit_card = '';
    refreshExpensesAndSummary();
  });

  document.getElementById('filter-payment').addEventListener('change', e => {
    state.filters.payment_method = e.target.value;
    refreshExpensesAndSummary();
  });

  document.getElementById('filter-recurring').addEventListener('change', e => {
    state.filters.recurring = e.target.value;
    refreshExpensesAndSummary();
  });

  let searchTimer = null;
  document.getElementById('filter-search').addEventListener('input', e => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.filters.q = e.target.value.trim();
      refreshExpensesAndSummary();
    }, 240);
  });

  document.getElementById('clear-filters-btn').addEventListener('click', () => {
    state.filters = {
      month: state.today.slice(0, 7),
      basis: 'cycle',
      credit_card: '',
      category: '',
      payment_method: '',
      q: '',
      recurring: '',
    };
    document.getElementById('filter-category').value = '';
    document.getElementById('filter-card').value = '';
    document.getElementById('top-card-select').value = '';
    document.getElementById('filter-payment').value = '';
    document.getElementById('filter-recurring').value = '';
    document.getElementById('filter-search').value = '';
    refreshExpensesAndSummary();
  });

  // Trend toggle
  document.querySelectorAll('[data-trend]').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-trend]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      state.trendMode = btn.dataset.trend;
      renderTrendChart();
    });
  });

  // Export dropdown & PDF Statement Import
  const exportMenuBtn = document.getElementById('export-menu-btn');
  const exportMenu = document.getElementById('export-menu');

  exportMenuBtn.addEventListener('click', e => {
    e.stopPropagation();
    const isOpen = exportMenu.classList.toggle('open');
    exportMenuBtn.setAttribute('aria-expanded', String(isOpen));
  });

  document.addEventListener('click', e => {
    if (!exportMenu.contains(e.target) && e.target !== exportMenuBtn) {
      exportMenu.classList.remove('open');
      exportMenuBtn.setAttribute('aria-expanded', 'false');
    }
  });

  document.getElementById('export-csv-btn').addEventListener('click', () => {
    exportMenu.classList.remove('open');
    exportMenuBtn.setAttribute('aria-expanded', 'false');
  });

  function renderPdfPreviewRows() {
    const tbody = document.getElementById('pdf-preview-tbody');
    const selectedCount = state.parsedPdfTransactions.filter(t => t.selected).length;
    document.getElementById('pdf-preview-summary').textContent =
      `Found ${state.parsedPdfTransactions.length} rows (${selectedCount} selected to import)`;
    document.getElementById('pdf-confirm-btn').textContent = `Import ${selectedCount} Selected`;

    const catOptions = (selectedId) => state.categories.map(c =>
      `<option value="${c.id}" ${c.id === selectedId ? 'selected' : ''}>${escapeHtml(c.name)}</option>`
    ).join('');

    const cardOptions = (selectedId) => [
      '<option value="">No Card</option>',
      ...state.credit_cards.map(card => {
        const suffix = card.last_four ? ` (••${card.last_four})` : '';
        return `<option value="${card.id}" ${card.id === selectedId ? 'selected' : ''}>${escapeHtml(card.name)}${escapeHtml(suffix)}</option>`;
      }),
    ].join('');

    tbody.innerHTML = state.parsedPdfTransactions.map((tx, idx) => {
      const badge = tx.is_refund
        ? '<span class="pill pill-emerald" style="margin-top:2px;">Refund</span>'
        : tx.is_credit
          ? '<span class="pill pill-neutral" style="margin-top:2px;">Bill Payment</span>'
          : '';
      return `
      <tr>
        <td><input type="checkbox" class="pdf-row-cb" data-idx="${idx}" ${tx.selected ? 'checked' : ''}></td>
        <td><input type="date" class="input pdf-row-date" data-idx="${idx}" value="${escapeHtml(tx.date)}"></td>
        <td>
          <input type="text" class="input pdf-row-title" data-idx="${idx}" value="${escapeHtml(tx.title)}" style="width:100%;">
          ${badge}
        </td>
        <td><select class="select pdf-row-card" data-idx="${idx}">${cardOptions(tx.credit_card_id)}</select></td>
        <td><select class="select pdf-row-cat" data-idx="${idx}">${catOptions(tx.category_id)}</select></td>
        <td style="text-align:right;"><input type="number" step="0.01" class="input pdf-row-amt" data-idx="${idx}" value="${tx.amount}" style="width:95px; text-align:right;"></td>
      </tr>
    `;
    }).join('');

    tbody.querySelectorAll('.pdf-row-cb').forEach(cb => {
      cb.addEventListener('change', () => {
        state.parsedPdfTransactions[Number(cb.dataset.idx)].selected = cb.checked;
        renderPdfPreviewRows();
      });
    });
    tbody.querySelectorAll('.pdf-row-date').forEach(inp => {
      inp.addEventListener('change', () => {
        state.parsedPdfTransactions[Number(inp.dataset.idx)].date = inp.value;
      });
    });
    tbody.querySelectorAll('.pdf-row-title').forEach(inp => {
      inp.addEventListener('input', () => {
        state.parsedPdfTransactions[Number(inp.dataset.idx)].title = inp.value;
      });
    });
    tbody.querySelectorAll('.pdf-row-card').forEach(sel => {
      sel.addEventListener('change', () => {
        state.parsedPdfTransactions[Number(sel.dataset.idx)].credit_card_id = sel.value ? Number(sel.value) : null;
      });
    });
    tbody.querySelectorAll('.pdf-row-cat').forEach(sel => {
      sel.addEventListener('change', () => {
        state.parsedPdfTransactions[Number(sel.dataset.idx)].category_id = Number(sel.value);
      });
    });
    tbody.querySelectorAll('.pdf-row-amt').forEach(inp => {
      inp.addEventListener('change', () => {
        state.parsedPdfTransactions[Number(inp.dataset.idx)].amount = inp.value;
      });
    });
  }

  document.getElementById('open-pdf-import-btn').addEventListener('click', () => {
    exportMenu.classList.remove('open');
    exportMenuBtn.setAttribute('aria-expanded', 'false');
    document.getElementById('pdf-upload-form').reset();
    document.getElementById('pdf-upload-error').textContent = '';
    document.getElementById('pdf-preview-section').style.display = 'none';
    state.parsedPdfTransactions = [];
    state.parsedPdfCardId = null;
    if (state.filters.credit_card) {
      document.getElementById('pdf-card').value = String(state.filters.credit_card);
    }
    document.getElementById('pdf-import-modal').classList.add('open');
  });

  document.getElementById('pdf-select-all').addEventListener('change', e => {
    state.parsedPdfTransactions.forEach(tx => {
      tx.selected = e.target.checked;
    });
    renderPdfPreviewRows();
  });

  document.getElementById('pdf-upload-form').addEventListener('submit', async e => {
    e.preventDefault();
    const errEl = document.getElementById('pdf-upload-error');
    errEl.textContent = '';
    const fileInput = document.getElementById('pdf-file');
    if (!fileInput.files || fileInput.files.length === 0) {
      errEl.textContent = 'Select a PDF file first.';
      return;
    }

    const formData = new FormData();
    formData.append('pdf_file', fileInput.files[0]);
    formData.append('credit_card_id', document.getElementById('pdf-card').value);
    formData.append('default_category_id', document.getElementById('pdf-default-category').value);
    formData.append('password', document.getElementById('pdf-password').value);

    const parseBtn = document.getElementById('pdf-parse-btn');
    parseBtn.disabled = true;
    parseBtn.textContent = 'Parsing...';
    try {
      const res = await fetch('/api/cards/import-pdf/', {
        method: 'POST',
        headers: { 'X-CSRFToken': getCsrfToken() },
        body: formData,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw data;

      state.parsedPdfTransactions = data.transactions || [];
      state.parsedPdfCardId = data.credit_card_id;
      document.getElementById('pdf-select-all').checked = true;
      document.getElementById('pdf-preview-section').style.display = 'block';
      renderPdfPreviewRows();
      showToast(`Parsed ${state.parsedPdfTransactions.length} statement lines`);
    } catch (err) {
      errEl.textContent = err.error || 'Could not parse PDF statement.';
      document.getElementById('pdf-preview-section').style.display = 'none';
    } finally {
      parseBtn.disabled = false;
      parseBtn.textContent = 'Parse Statement';
    }
  });

  document.getElementById('pdf-confirm-btn').addEventListener('click', async () => {
    const errEl = document.getElementById('pdf-upload-error');
    errEl.textContent = '';
    const chosen = state.parsedPdfTransactions.filter(t => t.selected);
    if (chosen.length === 0) {
      errEl.textContent = 'Select at least one transaction to import.';
      return;
    }
    try {
      const res = await apiFetch('/api/cards/import-pdf/confirm/', {
        method: 'POST',
        body: JSON.stringify({
          credit_card_id: state.parsedPdfCardId || document.getElementById('pdf-card').value || null,
          items: chosen,
        }),
      });
      closeModal('pdf-import-modal');
      showToast(`Imported ${res.imported_count} expenses from statement`);
      await refreshExpensesAndSummary();
    } catch (err) {
      errEl.textContent = err.error || 'Could not import selected expenses.';
    }
  });

  // Modal openers & closers
  document.getElementById('open-add-modal-btn').addEventListener('click', () => openExpenseModal(null));
  document.getElementById('open-categories-btn').addEventListener('click', () => {
    resetCategoryForm();
    renderCategoryManager();
    document.getElementById('categories-modal').classList.add('open');
  });
  document.getElementById('open-settings-btn').addEventListener('click', () => {
    document.getElementById('settings-currency').value = state.settings.currency_code;
    document.getElementById('settings-modal-error').textContent = '';
    document.getElementById('settings-modal').classList.add('open');
  });
  document.getElementById('cat-cancel-edit-btn').addEventListener('click', resetCategoryForm);

  document.querySelectorAll('[data-close-modal]').forEach(btn => {
    btn.addEventListener('click', () => closeModal(btn.dataset.closeModal));
  });
  document.querySelectorAll('.modal-backdrop').forEach(backdrop => {
    backdrop.addEventListener('click', e => {
      if (e.target === backdrop) backdrop.classList.remove('open');
    });
  });

  document.getElementById('theme-toggle-btn').addEventListener('click', () => {
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    if (isDark) {
      document.documentElement.removeAttribute('data-theme');
      localStorage.setItem('ledgerflow-theme', 'light');
    } else {
      document.documentElement.setAttribute('data-theme', 'dark');
      localStorage.setItem('ledgerflow-theme', 'dark');
    }
  });

  // Initialize controls
  document.getElementById('quick-date').value = state.today;
  document.getElementById('filter-search').value = state.filters.q || '';
  document.getElementById('filter-payment').value = state.filters.payment_method || '';
  document.getElementById('filter-recurring').value = state.filters.recurring || '';
  if (window.location.hash === '#cards') {
    switchTab('cards');
  }
  syncUrlAndExport();
  renderAll();
})();
