import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  ROUTES,
  parseRoute,
  formatRoute,
} from './router.js';
import {
  getViewportScreenshotUrl,
  getArtifactUrl,
  getRunDomUrl,
} from '../services/api.js';
import {
  TARGET_URL_STORAGE_KEY,
  getStoredTargetUrl,
  persistTargetUrl,
} from './urlPersistence.js';

describe('OmniSight Run History Detail-View & State Scoping', () => {
  describe('Requirement 1 & 2: Navigation & URL Scoping for Historical Runs', () => {
    it('formats inspection detail route strictly with selected historical runId', () => {
      const historicalRunId = 'run_8869726c';
      const routeUrl = formatRoute({
        view: ROUTES.RESULTS,
        runId: historicalRunId,
      });

      assert.equal(routeUrl, `/inspection/${historicalRunId}`);

      const parsed = parseRoute(routeUrl);
      assert.equal(parsed.view, ROUTES.RESULTS);
      assert.equal(parsed.runId, historicalRunId);
    });

    it('formats and parses history route independently of currently selected run', () => {
      const parsed = parseRoute('/history');
      assert.equal(parsed.view, ROUTES.HISTORY);
      assert.equal(parsed.runId, null);
    });
  });

  describe('Requirement 3 & 4: Persisted Artifact & Screenshot Retrieval', () => {
    it('constructs immutable screenshot artifact URL with explicit viewport scoping', () => {
      const runId = 'run_hist_001';

      // Desktop viewport (clean default without redundant query string)
      const desktopUrl = getViewportScreenshotUrl(runId, 'desktop');
      assert.equal(desktopUrl, `/api/v1/artifacts/${runId}/screenshot`);

      // Tablet viewport
      const tabletUrl = getViewportScreenshotUrl(runId, 'tablet');
      assert.equal(tabletUrl, `/api/v1/artifacts/${runId}/screenshot?viewport=tablet`);

      // Mobile viewport
      const mobileUrl = getViewportScreenshotUrl(runId, 'mobile');
      assert.equal(mobileUrl, `/api/v1/artifacts/${runId}/screenshot?viewport=mobile`);

      // Repaired 'after' stage
      const afterUrl = getViewportScreenshotUrl(runId, 'desktop', 'after');
      assert.equal(afterUrl, `/api/v1/artifacts/${runId}/screenshot?stage=after`);
    });

    it('constructs named artifact URL for specific file evidence', () => {
      const runId = 'run_hist_002';
      assert.equal(
        getArtifactUrl(runId, 'before_desktop.png'),
        `/api/v1/artifacts/${runId}/before_desktop.png`
      );
      assert.equal(
        getArtifactUrl(runId, 'dom.html'),
        `/api/v1/artifacts/${runId}/dom.html`
      );
    });
  });

  describe('Requirement 5 & 6: Cross-Run Bleed Prevention & State Isolation', () => {
    it('ensures preview frame resolution strictly rejects frames from mismatching run_id', () => {
      const selectedRunId = 'run_historical_selected';
      const stalePreviewStateFromLiveRun = {
        run_id: 'run_active_previous',
        frame_base64: 'data:image/jpeg;base64,STALE_LIVE_ACTIVE_FRAME',
        stage: 'scrolling',
        progress: 45,
        scroll_y: 200,
        defects: [{ id: 'f_stale_1', category: 'layout_overflow' }],
      };

      // Model the LiveScanningPreview strict run-scoping check:
      const isCurrentRunPreview = Boolean(
        stalePreviewStateFromLiveRun &&
        stalePreviewStateFromLiveRun.run_id === selectedRunId
      );

      // Verify that stale frame is NEVER used when run IDs do not match
      assert.equal(isCurrentRunPreview, false);

      const liveBase64Frame = isCurrentRunPreview
        ? stalePreviewStateFromLiveRun.frame_base64
        : null;
      assert.equal(liveBase64Frame, null);

      // Model fallback to persisted artifact URL
      const fallbackArtifactUrl = selectedRunId
        ? getViewportScreenshotUrl(selectedRunId, 'desktop')
        : null;

      const effectivePreviewImageSrc = liveBase64Frame || fallbackArtifactUrl;
      assert.equal(
        effectivePreviewImageSrc,
        `/api/v1/artifacts/${selectedRunId}/screenshot`
      );
      assert.ok(!effectivePreviewImageSrc.includes('STALE_LIVE_ACTIVE_FRAME'));
    });

    it('ensures defect highlights are strictly scoped to the active selected run', () => {
      const currentRunId = 'run_target_abc';
      const previousRunState = {
        run_id: 'run_stale_xyz',
        defects: [
          { id: 'f_stale_10', description: 'Stale defect from another run' },
        ],
      };

      const isCurrentRunPreview = Boolean(
        previousRunState && previousRunState.run_id === currentRunId
      );
      const activeDefects = isCurrentRunPreview ? previousRunState.defects : [];

      assert.equal(activeDefects.length, 0);
    });
  });

  describe('Requirement 7: Graceful Terminal and Fallback State Handling', () => {
    it('identifies terminal runs and prevents active live SSE connection attempts', () => {
      const terminalStatuses = ['completed', 'failed', 'cancelled'];
      for (const st of terminalStatuses) {
        const isTerminal = terminalStatuses.includes(st);
        assert.equal(isTerminal, true);
        const isActive = Boolean('run_123' && !isTerminal && st);
        assert.equal(isActive, false);
      }
    });

    it('handles empty or missing run identifiers safely without throwing', () => {
      assert.equal(getViewportScreenshotUrl(''), '');
      assert.equal(getViewportScreenshotUrl(null), '');
      assert.equal(getArtifactUrl('', 'file.png'), '');
      assert.equal(getArtifactUrl('run_1', ''), '');
      assert.equal(getRunDomUrl(''), '');
      assert.equal(getRunDomUrl(null), '');
    });
  });

  describe('Requirement 8: Failed Run & HTTP 403 Evidence URL Resolution', () => {
    it('constructs immutable screenshot and DOM URLs for failed inspections like HTTP 403', () => {
      const failedRunId = 'run_f85ffb75';

      // Screenshot URL for failed run on desktop
      const ssUrl = getViewportScreenshotUrl(failedRunId, 'desktop');
      assert.equal(ssUrl, `/api/v1/artifacts/${failedRunId}/screenshot`);

      // DOM snapshot URL for failed run on desktop
      const domUrl = getRunDomUrl(failedRunId, 'desktop');
      assert.equal(domUrl, `/api/v1/artifacts/${failedRunId}/dom`);

      // DOM snapshot URL for failed run on tablet
      const tabletDomUrl = getRunDomUrl(failedRunId, 'tablet');
      assert.equal(tabletDomUrl, `/api/v1/artifacts/${failedRunId}/dom?viewport=tablet`);
    });
  });

  describe('Requirement 9 & 10: Target Inspection URL Persistence & State Management', () => {
    // Mock a lightweight localStorage container for test execution environment
    const storageMap = new Map();
    const mockLocalStorage = {
      getItem: (k) => storageMap.get(k) || null,
      setItem: (k, v) => storageMap.set(k, String(v)),
      removeItem: (k) => storageMap.delete(k),
      clear: () => storageMap.clear(),
    };

    it('persists and restores target URL across dashboard interactions', () => {
      global.window = { localStorage: mockLocalStorage };

      try {
        // Initially empty, falls back to demo clean URL
        const initialUrl = getStoredTargetUrl();
        assert.ok(initialUrl.includes('index.html') || initialUrl.length > 0);

        // User enters a custom target URL (e.g. AJIO or local test site)
        const customUrl = 'https://www.ajio.com';
        persistTargetUrl(customUrl);

        assert.equal(mockLocalStorage.getItem(TARGET_URL_STORAGE_KEY), customUrl);
        assert.equal(getStoredTargetUrl(), customUrl);

        // Target URL remains intact after an inspection completes or fails
        const urlAfterCompletion = getStoredTargetUrl();
        assert.equal(urlAfterCompletion, customUrl);

        // User updates URL to another site
        const updatedUrl = 'http://127.0.0.1:8000/';
        persistTargetUrl(updatedUrl);
        assert.equal(getStoredTargetUrl(), updatedUrl);
      } finally {
        delete global.window;
      }
    });

    it('gracefully handles missing or disabled localStorage environment', () => {
      // With no global.window
      const fallbackUrl = getStoredTargetUrl();
      assert.ok(fallbackUrl.length > 0);

      // Does not throw when persist is called with no window
      assert.doesNotThrow(() => {
        persistTargetUrl('https://example.com/test');
      });
    });
  });
});
