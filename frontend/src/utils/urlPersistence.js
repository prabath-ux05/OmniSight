import { constructDemoUrl } from '../services/api.js';

export const TARGET_URL_STORAGE_KEY = 'omnisight_target_url';

/**
 * Retrieves the persisted target inspection URL from browser localStorage.
 * Falls back to demo site clean URL if none is saved.
 *
 * @returns {string} The stored or default target URL.
 */
export function getStoredTargetUrl() {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      const stored = window.localStorage.getItem(TARGET_URL_STORAGE_KEY);
      if (stored && typeof stored === 'string' && stored.trim()) {
        return stored.trim();
      }
    }
  } catch {
    // Graceful fallback if localStorage is disabled or restricted
  }
  return constructDemoUrl('', 'clean');
}

/**
 * Persists the given target inspection URL to browser localStorage.
 * Avoids storing empty or invalid values.
 *
 * @param {string} newUrl - The URL string to persist.
 */
export function persistTargetUrl(newUrl) {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      if (newUrl && typeof newUrl === 'string' && newUrl.trim()) {
        window.localStorage.setItem(TARGET_URL_STORAGE_KEY, newUrl.trim());
      }
    }
  } catch {
    // Graceful fallback if localStorage is disabled or restricted
  }
}
