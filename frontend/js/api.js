/**
 * Stratton Oakmont Backend API Client
 */

// Default to local FastAPI backend on port 8000 during split local dev; otherwise use same-origin
const isLocalhost = window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1';
const API_BASE_URL = isLocalhost && window.location.port !== '8000'
  ? 'http://localhost:8000'
  : window.location.origin;

export class ApiClient {
  static async checkHealth() {
    try {
      const res = await fetch(`${API_BASE_URL}/api/v1/health`, {
        method: 'GET',
        headers: { 'Accept': 'application/json' }
      });
      return res.ok;
    } catch (e) {
      return false;
    }
  }

  static async optimizePortfolio(payload) {
    const res = await fetch(`${API_BASE_URL}/api/v1/optimize`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json'
      },
      body: JSON.stringify(payload)
    });

    if (!res.ok) {
      let errorMsg = 'Optimization request failed';
      try {
        const errJson = await res.json();
        errorMsg = errJson.detail || errJson.message || errorMsg;
      } catch (e) {
        errorMsg = `Server error HTTP ${res.status}`;
      }
      throw new Error(errorMsg);
    }

    return await res.json();
  }

  static async sendChatMessage(message, conversationHistory = [], portfolioContext = null) {
    const res = await fetch(`${API_BASE_URL}/api/v1/chat`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json'
      },
      body: JSON.stringify({
        message,
        conversation_history: conversationHistory,
        portfolio_context: portfolioContext
      })
    });

    if (!res.ok) {
      let errorMsg = 'Chat request failed';
      try {
        const errJson = await res.json();
        errorMsg = errJson.detail || errJson.message || errorMsg;
      } catch (e) {
        errorMsg = `Server error HTTP ${res.status}`;
      }
      throw new Error(errorMsg);
    }

    return await res.json();
  }

  static async regenerateMemo(mode, portfolioContext) {
    const res = await fetch(`${API_BASE_URL}/api/v1/memo/regenerate`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json'
      },
      body: JSON.stringify({
        mode,
        portfolio_context: portfolioContext
      })
    });

    if (!res.ok) {
      throw new Error('Failed to regenerate memo');
    }

    return await res.json();
  }

  static async getTickerInfo(symbol) {
    try {
      const res = await fetch(`${API_BASE_URL}/api/v1/ticker-info?symbol=${encodeURIComponent(symbol)}`, {
        method: 'GET',
        headers: { 'Accept': 'application/json' }
      });
      if (!res.ok) return null;
      return await res.json();
    } catch (e) {
      return null;
    }
  }
}

