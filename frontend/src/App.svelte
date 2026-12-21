<script>
  import CompanyResearch from './lib/CompanyResearch.svelte';
  import ReplayView from './lib/ReplayView.svelte';
  import SystemStatus from './lib/SystemStatus.svelte';

  function initialView() {
    const params = new URLSearchParams(window.location.search);
    const requested = params.get('view');
    return ['replay', 'status'].includes(requested) ? requested : 'research';
  }

  let view = $state(initialView());

  function switchView(nextView) {
    if (view === nextView) return;
    view = nextView;
    if (window.location.protocol === 'file:') return;
    if (nextView !== 'research') {
      window.history.replaceState(null, '', `${window.location.pathname}?view=${nextView}`);
    } else {
      window.history.replaceState(null, '', window.location.pathname);
    }
  }
</script>

<header class="site-header">
  <div class="masthead">
    <span class="brand"><i class="mark" aria-hidden="true">▥</i> Market Desk</span>
    <span class="context">{view === 'status' ? 'System Status' : view === 'replay' ? 'Archive replay' : 'Company research'}</span>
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
      <button type="button" class:active={view === 'status'} aria-pressed={view === 'status'}
        onclick={() => switchView('status')}>System Status</button>
    </div>
  </div>
</header>

{#if view === 'status'}
  <SystemStatus />
{:else if view === 'replay'}
  <ReplayView />
{:else}
  <CompanyResearch />
{/if}
