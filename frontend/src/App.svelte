<script>
  import CompanyResearch from './lib/CompanyResearch.svelte';
  import ReplayView from './lib/ReplayView.svelte';

  function initialView() {
    const params = new URLSearchParams(window.location.search);
    return params.get('view') === 'replay' ? 'replay' : 'research';
  }

  let view = $state(initialView());

  function switchView(nextView) {
    if (view === nextView) return;
    view = nextView;
    if (window.location.protocol === 'file:') return;
    if (nextView === 'replay') {
      window.history.replaceState(null, '', `${window.location.pathname}?view=replay`);
    } else {
      window.history.replaceState(null, '', window.location.pathname);
    }
  }
</script>

<header class="site-header">
  <div class="masthead">
    <span class="brand"><i class="mark" aria-hidden="true">▥</i> Market Desk</span>
    <span class="context">{view === 'replay' ? 'Archive replay' : 'Company research'}</span>
    <div class="view-switcher" role="navigation" aria-label="Dashboard views">
      <button
        type="button"
        class:active={view === 'research'}
        aria-pressed={view === 'research'}
        onclick={() => switchView('research')}
      >
        Company research
      </button>
      <button
        type="button"
        class:active={view === 'replay'}
        aria-pressed={view === 'replay'}
        onclick={() => switchView('replay')}
      >
        Archive replay
      </button>
    </div>
  </div>
</header>

{#if view === 'replay'}
  <ReplayView />
{:else}
  <CompanyResearch />
{/if}
