/**
 * CollegeHub Chatbot Interactive College Info & Cutoff Tabs Renderer
 * Shared across pages/faqs.html and pages/index.html.
 */
(function (root) {
  'use strict';

  function esc(val) {
    return String(val == null ? '' : val).replace(/[&<>"']/g, function (m) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' }[m];
    });
  }

  function formatRounds(row) {
    var parts = [];
    if (row.r1 != null) parts.push('R1: ' + Number(row.r1).toFixed(2) + '%');
    if (row.r2 != null) parts.push('R2: ' + Number(row.r2).toFixed(2) + '%');
    if (row.r3 != null) parts.push('R3: ' + Number(row.r3).toFixed(2) + '%');
    if (!parts.length && row.latest_pct != null) {
      parts.push((row.latest_round || 'CAP') + ': ' + Number(row.latest_pct).toFixed(2) + '%');
    }
    return parts.join(' • ');
  }

  function renderFeRows(panel, category, filterText) {
    var rows = (panel.fe_cutoffs && panel.fe_cutoffs[category]) || [];
    var needle = (filterText || '').trim().toLowerCase();
    if (needle) {
      rows = rows.filter(function (r) {
        return (r.branch || '').toLowerCase().indexOf(needle) !== -1;
      });
    }
    if (!rows.length) {
      return '<div class="text-[11px] text-on-surface-variant py-3 text-center">No matching First-Year CAP cutoffs found for this selection.</div>';
    }
    return rows.map(function (r) {
      var rankStr = r.latest_rank != null ? ('Rank #' + Number(r.latest_rank).toLocaleString()) : '';
      var pctStr = r.latest_pct != null ? (Number(r.latest_pct).toFixed(2) + '%ile') : 'N/A';
      return (
        '<div class="p-2.5 rounded-xl bg-surface-container-low border border-surface-container-high/70 flex flex-col gap-1">' +
          '<div class="flex items-start justify-between gap-2">' +
            '<span class="text-xs font-bold text-primary leading-snug">' + esc(r.branch) + '</span>' +
            '<span class="shrink-0 px-2 py-0.5 rounded-md bg-secondary-container text-on-secondary-container text-[11px] font-bold">' + esc(pctStr) + '</span>' +
          '</div>' +
          '<div class="flex items-center justify-between gap-2 text-[11px] text-on-surface-variant">' +
            '<span>' + esc(formatRounds(r)) + '</span>' +
            '<span class="font-semibold text-on-surface">' + esc([rankStr, r.seat_code].filter(Boolean).join(' • ')) + '</span>' +
          '</div>' +
        '</div>'
      );
    }).join('');
  }

  function renderDsyRows(panel, category, filterText) {
    var rows = (panel.dsy_cutoffs && panel.dsy_cutoffs[category]) || [];
    var needle = (filterText || '').trim().toLowerCase();
    if (needle) {
      rows = rows.filter(function (r) {
        return (r.branch || '').toLowerCase().indexOf(needle) !== -1;
      });
    }
    if (!rows.length) {
      return '<div class="text-[11px] text-on-surface-variant py-3 text-center">No Direct Second Year (DSY) cutoff rows found for this selection.</div>';
    }
    return rows.map(function (r) {
      var marksStr = r.marks != null ? (Number(r.marks).toFixed(2) + '% Diploma') : '';
      var rankStr = r.rank != null ? ('Rank #' + Number(r.rank).toLocaleString()) : '';
      return (
        '<div class="p-2.5 rounded-xl bg-surface-container-low border border-surface-container-high/70 flex flex-col gap-1">' +
          '<div class="flex items-start justify-between gap-2">' +
            '<span class="text-xs font-bold text-primary leading-snug">' + esc(r.branch) + '</span>' +
            '<span class="shrink-0 px-2 py-0.5 rounded-md bg-secondary-container text-on-secondary-container text-[11px] font-bold">' + esc(marksStr || rankStr || 'Allotted') + '</span>' +
          '</div>' +
          '<div class="flex items-center justify-between gap-2 text-[11px] text-on-surface-variant">' +
            '<span>' + esc([r.round, r.academic_year].filter(Boolean).join(' • ')) + '</span>' +
            '<span class="font-semibold text-on-surface">' + esc([rankStr, r.seat_code].filter(Boolean).join(' • ')) + '</span>' +
          '</div>' +
        '</div>'
      );
    }).join('');
  }

  function buildPanelElement(panel, onFollowUp) {
    var card = document.createElement('div');
    card.className = 'mt-3 rounded-2xl border border-surface-container-high bg-surface-bright overflow-hidden shadow-xs';

    var activeTab = panel.default_tab || 'overview';
    var feCat = panel.fe_default_category || (panel.fe_categories && panel.fe_categories[0]) || 'OPEN';
    var dsyCat = panel.dsy_default_category || (panel.dsy_categories && panel.dsy_categories[0]) || 'OPEN';

    var feCount = panel.fe_categories && panel.fe_categories.length && panel.fe_cutoffs[feCat]
      ? panel.fe_cutoffs[feCat].length : 0;
    var dsyCount = panel.dsy_categories && panel.dsy_categories.length && panel.dsy_cutoffs[dsyCat]
      ? panel.dsy_cutoffs[dsyCat].length : 0;
    var branchesCount = (panel.branches || []).length;

    var tabs = [
      { id: 'overview', label: 'College Info' },
      { id: 'fe', label: '1st Year Cutoff' + (feCount ? ' (' + feCount + ')' : '') },
      { id: 'dsy', label: 'DSY Cutoff' + (dsyCount ? ' (' + dsyCount + ')' : '') },
      { id: 'branches', label: 'Branches & Fees' + (branchesCount ? ' (' + branchesCount + ')' : '') }
    ];

    var html = '';
    html += '<div class="px-3.5 py-2.5 bg-surface-container-low border-b border-surface-container-high flex flex-wrap items-center justify-between gap-2">';
    html += '  <div class="min-w-0">';
    html += '    <div class="text-xs sm:text-sm font-bold text-primary truncate">' + esc(panel.name) + '</div>';
    html += '    <div class="text-[11px] text-on-surface-variant">' + esc([panel.district, 'DTE Code ' + panel.code, panel.intake ? (Number(panel.intake).toLocaleString() + ' seats') : ''].filter(Boolean).join(' • ')) + '</div>';
    html += '  </div>';
    if (panel.website) {
      html += '  <a href="' + esc(panel.website) + '" target="_blank" rel="noopener" class="text-[11px] font-bold text-secondary hover:underline shrink-0">Official Site ↗</a>';
    }
    html += '</div>';

    // Choice Tab Bar
    html += '<div class="px-2.5 pt-2 bg-surface-container-low/60 border-b border-surface-container-high flex items-center gap-1 overflow-x-auto scrollbar-none" role="tablist">';
    tabs.forEach(function (t) {
      html += '<button type="button" role="tab" data-tab="' + t.id + '" class="ch-tab-btn shrink-0 px-2.5 py-1.5 rounded-t-lg text-[11px] font-bold transition-colors border-b-2 ' +
        (t.id === activeTab
          ? 'border-secondary text-secondary bg-surface-container-lowest'
          : 'border-transparent text-on-surface-variant hover:text-primary') +
        '">' + esc(t.label) + '</button>';
    });
    html += '</div>';

    // Tab Body
    html += '<div class="p-3 bg-surface-container-lowest text-xs space-y-2.5">';

    // 1) Overview Panel
    html += '<div data-panel="overview" class="' + (activeTab === 'overview' ? '' : 'hidden') + ' space-y-2">';
    html += '  <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px]">';
    html += '    <div class="p-2 rounded-xl bg-surface-container-low"><span class="text-on-surface-variant block">Location</span><span class="font-semibold text-on-surface">' + esc(panel.address || panel.district || 'Maharashtra') + '</span></div>';
    html += '    <div class="p-2 rounded-xl bg-surface-container-low"><span class="text-on-surface-variant block">Type / Autonomy</span><span class="font-semibold text-on-surface">' + esc(panel.status || 'Engineering Institute') + '</span></div>';
    html += '    <div class="p-2 rounded-xl bg-surface-container-low"><span class="text-on-surface-variant block">University</span><span class="font-semibold text-on-surface">' + esc(panel.university || 'State University') + '</span></div>';
    html += '    <div class="p-2 rounded-xl bg-surface-container-low"><span class="text-on-surface-variant block">Sanctioned Intake</span><span class="font-semibold text-on-surface">' + esc(panel.intake ? Number(panel.intake).toLocaleString() + ' total seats' : 'See branches') + '</span></div>';
    html += '  </div>';
    if ((panel.placements && panel.placements.length) || (panel.contacts && panel.contacts.length)) {
      html += '<div class="p-2.5 rounded-xl bg-surface-container-low space-y-1 text-[11px]">';
      (panel.placements || []).forEach(function (p) {
        html += '<div><span class="font-bold text-secondary">Placement (' + esc(p.year) + '):</span> ' + esc(p.metric + ' ' + p.amount) + '</div>';
      });
      (panel.contacts || []).forEach(function (ct) {
        html += '<div><span class="font-bold text-primary">' + esc(ct.type) + ':</span> ' + esc(ct.value) + '</div>';
      });
      html += '</div>';
    }
    html += '  <div class="flex flex-wrap items-center gap-1.5 pt-1">';
    html += '    <button type="button" data-jump="fe" class="px-2.5 py-1 rounded-lg bg-secondary-container text-on-secondary-container text-[11px] font-bold hover:opacity-90">View 1st Year Cutoffs &rarr;</button>';
    html += '    <button type="button" data-jump="dsy" class="px-2.5 py-1 rounded-lg bg-surface-container text-primary text-[11px] font-bold hover:bg-surface-container-high border border-surface-container-high">View DSY Cutoffs &rarr;</button>';
    html += '    <a href="recommendations.html" class="px-2.5 py-1 rounded-lg bg-surface-container text-secondary text-[11px] font-bold hover:bg-surface-container-high border border-surface-container-high">College Predictor</a>';
    html += '  </div>';
    html += '</div>';

    // 2) First-Year Cutoffs Panel
    html += '<div data-panel="fe" class="' + (activeTab === 'fe' ? '' : 'hidden') + ' space-y-2">';
    if (panel.fe_categories && panel.fe_categories.length) {
      html += '  <div class="flex items-center justify-between gap-2 flex-wrap">';
      html += '    <div class="flex items-center gap-1 flex-wrap" data-cat-group="fe">';
      panel.fe_categories.forEach(function (cat) {
        html += '<button type="button" data-cat="' + esc(cat) + '" class="ch-cat-btn px-2 py-0.5 rounded-md text-[10px] font-bold transition-colors ' +
          (cat === feCat ? 'bg-secondary text-on-secondary' : 'bg-surface-container text-on-surface-variant hover:text-primary') +
          '">' + esc(cat) + '</button>';
      });
      html += '    </div>';
      if (feCount > 4) {
        html += '    <input type="text" data-filter="fe" placeholder="Filter branch..." class="px-2.5 py-1 rounded-lg bg-surface-container-low border border-surface-container-high text-[11px] text-on-surface focus:outline-none focus:ring-1 focus:ring-secondary w-36">';
      }
      html += '  </div>';
      html += '  <div data-list="fe" class="max-h-60 overflow-y-auto space-y-1.5 pr-0.5">' + renderFeRows(panel, feCat, '') + '</div>';
      html += '  <div class="text-[10px] text-on-surface-variant">Source: Maharashtra State CET Cell CAP 2025-26 closing percentiles &amp; merit ranks.</div>';
    } else {
      html += '  <div class="text-[11px] text-on-surface-variant py-2">First-Year CAP percentile cutoffs are not yet published for this institute in our KB. Check <a href="recommendations.html" class="text-secondary font-bold underline">College Predictor</a> or cetcell.mahacet.org.</div>';
    }
    html += '</div>';

    // 3) DSY Cutoffs Panel
    html += '<div data-panel="dsy" class="' + (activeTab === 'dsy' ? '' : 'hidden') + ' space-y-2">';
    if (panel.dsy_categories && panel.dsy_categories.length) {
      html += '  <div class="flex items-center justify-between gap-2 flex-wrap">';
      html += '    <div class="flex items-center gap-1 flex-wrap" data-cat-group="dsy">';
      panel.dsy_categories.forEach(function (cat) {
        html += '<button type="button" data-cat="' + esc(cat) + '" class="ch-cat-btn px-2 py-0.5 rounded-md text-[10px] font-bold transition-colors ' +
          (cat === dsyCat ? 'bg-secondary text-on-secondary' : 'bg-surface-container text-on-surface-variant hover:text-primary') +
          '">' + esc(cat) + '</button>';
      });
      html += '    </div>';
      if (dsyCount > 4) {
        html += '    <input type="text" data-filter="dsy" placeholder="Filter branch..." class="px-2.5 py-1 rounded-lg bg-surface-container-low border border-surface-container-high text-[11px] text-on-surface focus:outline-none focus:ring-1 focus:ring-secondary w-36">';
      }
      html += '  </div>';
      html += '  <div data-list="dsy" class="max-h-60 overflow-y-auto space-y-1.5 pr-0.5">' + renderDsyRows(panel, dsyCat, '') + '</div>';
      html += '  <div class="text-[10px] text-on-surface-variant">Direct Second Year (DSY/DSE) lateral entry diploma percentage &amp; merit ranks.</div>';
    } else {
      html += '  <div class="text-[11px] text-on-surface-variant py-2">No Direct Second Year (DSY/DSE) allotments were recorded in the loaded CAP matrix for ' + esc(panel.name) + '.</div>';
    }
    html += '</div>';

    // 4) Branches & Fees Panel
    html += '<div data-panel="branches" class="' + (activeTab === 'branches' ? '' : 'hidden') + ' space-y-2.5">';
    if ((panel.branches || []).length) {
      html += '  <div><div class="text-[11px] font-bold text-primary mb-1.5">Sanctioned Engineering Branches (' + panel.branches.length + ')</div>';
      html += '  <div class="flex flex-wrap gap-1.5 max-h-40 overflow-y-auto">';
      panel.branches.forEach(function (b) {
        html += '<span class="px-2 py-1 rounded-lg bg-surface-container-low border border-surface-container-high text-[11px] font-semibold text-on-surface">' + esc(b) + '</span>';
      });
      html += '  </div></div>';
    }
    if (panel.fees && panel.fees.length) {
      html += '  <div><div class="text-[11px] font-bold text-primary mb-1">Verified Annual Fees</div><div class="space-y-1 text-[11px]">';
      panel.fees.forEach(function (f) {
        html += '<div class="flex items-center justify-between p-2 rounded-lg bg-surface-container-low"><span>' + esc(f.course + ' (' + f.component + ')') + '</span><span class="font-bold text-secondary">' + esc(f.amount) + '</span></div>';
      });
      html += '  </div></div>';
    }
    if ((!panel.fees || !panel.fees.length) && (!panel.placements || !panel.placements.length)) {
      html += '  <div class="text-[11px] text-on-surface-variant">Detailed annual fee structure &amp; placement breakdown are verified via the college website' + (panel.website ? ' (' + esc(panel.website) + ')' : '') + '.</div>';
    }
    html += '</div>';

    html += '</div>'; // end tab body

    card.innerHTML = html;

    function switchTab(targetTab) {
      activeTab = targetTab;
      card.querySelectorAll('.ch-tab-btn').forEach(function (btn) {
        var isOn = btn.getAttribute('data-tab') === targetTab;
        btn.classList.toggle('border-secondary', isOn);
        btn.classList.toggle('text-secondary', isOn);
        btn.classList.toggle('bg-surface-container-lowest', isOn);
        btn.classList.toggle('border-transparent', !isOn);
        btn.classList.toggle('text-on-surface-variant', !isOn);
      });
      card.querySelectorAll('[data-panel]').forEach(function (p) {
        p.classList.toggle('hidden', p.getAttribute('data-panel') !== targetTab);
      });
    }

    card.querySelectorAll('.ch-tab-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        switchTab(btn.getAttribute('data-tab'));
      });
    });

    card.querySelectorAll('[data-jump]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        switchTab(btn.getAttribute('data-jump'));
      });
    });

    ['fe', 'dsy'].forEach(function (mode) {
      var group = card.querySelector('[data-cat-group="' + mode + '"]');
      var listEl = card.querySelector('[data-list="' + mode + '"]');
      var filterEl = card.querySelector('[data-filter="' + mode + '"]');
      function refresh() {
        var curCat = mode === 'fe' ? feCat : dsyCat;
        var qTxt = filterEl ? filterEl.value : '';
        if (listEl) {
          listEl.innerHTML = mode === 'fe' ? renderFeRows(panel, curCat, qTxt) : renderDsyRows(panel, curCat, qTxt);
        }
      }
      if (group) {
        group.querySelectorAll('.ch-cat-btn').forEach(function (btn) {
          btn.addEventListener('click', function () {
            var next = btn.getAttribute('data-cat');
            if (mode === 'fe') feCat = next; else dsyCat = next;
            group.querySelectorAll('.ch-cat-btn').forEach(function (b) {
              var on = b.getAttribute('data-cat') === next;
              b.classList.toggle('bg-secondary', on);
              b.classList.toggle('text-on-secondary', on);
              b.classList.toggle('bg-surface-container', !on);
              b.classList.toggle('text-on-surface-variant', !on);
            });
            refresh();
          });
        });
      }
      if (filterEl) {
        filterEl.addEventListener('input', refresh);
      }
    });

    if (typeof onFollowUp === 'function') {
      card.querySelectorAll('[data-followup]').forEach(function (btn) {
        btn.addEventListener('click', function () {
          onFollowUp(btn.getAttribute('data-followup'));
        });
      });
    }

    return card;
  }

  function renderInto(container, result, onAskQuery) {
    if (!container || !result) return;
    if (Array.isArray(result.college_choices) && result.college_choices.length) {
      var wrap = document.createElement('div');
      wrap.className = 'mt-3 flex flex-wrap gap-1.5';
      result.college_choices.forEach(function (c) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'text-left text-[11px] font-bold px-2.5 py-1.5 rounded-xl bg-surface-container hover:bg-secondary-container text-primary hover:text-on-secondary-container border border-surface-container-high transition-colors';
        btn.textContent = c.name + (c.district ? ' (' + c.district + ')' : '');
        btn.addEventListener('click', function () {
          if (typeof onAskQuery === 'function') {
            onAskQuery(c.name + ' code ' + c.code);
          }
        });
        wrap.appendChild(btn);
      });
      container.appendChild(wrap);
    }

    if (Array.isArray(result.college_panels) && result.college_panels.length) {
      result.college_panels.forEach(function (panel) {
        container.appendChild(buildPanelElement(panel, onAskQuery));
      });
    }
  }

  root.CollegeHubChatWidgets = {
    renderInto: renderInto,
    buildPanelElement: buildPanelElement
  };
})(typeof window !== 'undefined' ? window : this);
