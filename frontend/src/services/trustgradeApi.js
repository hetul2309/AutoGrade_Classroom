/**
 * trustgradeApi.js
 * Frontend API service for TrustGrade security badges and explainability insights.
 */

import { apiRequest } from '../api';

let cachedTrustgradeEnabled = null;

export async function getTrustgradeStatusApi() {
  if (cachedTrustgradeEnabled !== null) {
    return cachedTrustgradeEnabled;
  }
  try {
    const res = await apiRequest('/trustgrade/status');
    cachedTrustgradeEnabled = Boolean(res?.enabled);
    return cachedTrustgradeEnabled;
  } catch {
    cachedTrustgradeEnabled = false;
    return false;
  }
}
