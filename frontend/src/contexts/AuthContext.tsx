import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { authApi } from '../services/authApi';
import type { AuthSessionOut, ShopSummaryOut, UserOut } from '../types/auth';

interface AuthContextValue {
  accessToken: string | null;
  user: UserOut | null;
  shops: ShopSummaryOut[];
  activeShopId: number | null;
  activeShop: ShopSummaryOut | null;
  shopContextVersion: number;
  isRestoring: boolean;
  isAuthenticated: boolean;
  applySession: (session: AuthSessionOut) => void;
  selectShop: (shopId: number) => Promise<void>;
  refreshShops: () => Promise<void>;
  forceClearSession: () => void;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);
const AUTH_CHANNEL_NAME = 'voicekhata_auth';

export function AuthProvider({ children }: { children: ReactNode }) {
  // Access token is kept strictly in memory (never localStorage or BroadcastChannel)
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserOut | null>(null);
  const [shops, setShops] = useState<ShopSummaryOut[]>([]);
  const [activeShopId, setActiveShopId] = useState<number | null>(null);
  const [shopContextVersion, setShopContextVersion] = useState<number>(1);
  const [isRestoring, setIsRestoring] = useState<boolean>(true);
  const epochRef = useRef<number>(0);
  const channelRef = useRef<BroadcastChannel | null>(null);

  const applySession = useCallback((session: AuthSessionOut) => {
    epochRef.current += 1;
    setAccessToken(session.access_token);
    setUser(session.user);
    setShops(session.shops);
    setActiveShopId(session.active_shop_id);
    setShopContextVersion(session.shop_context_version ?? 1);
  }, []);

  const clearSession = useCallback(() => {
    epochRef.current += 1;
    setAccessToken(null);
    setUser(null);
    setShops([]);
    setActiveShopId(null);
    setShopContextVersion(1);
  }, []);

  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return;
    const ch = new BroadcastChannel(AUTH_CHANNEL_NAME);
    channelRef.current = ch;
    ch.onmessage = (ev: MessageEvent<{ type?: string }>) => {
      if (ev.data?.type === 'LOGOUT') {
        clearSession();
      }
    };
    return () => {
      ch.close();
      channelRef.current = null;
    };
  }, [clearSession]);

  useEffect(() => {
    let active = true;
    const startEpoch = epochRef.current;
    (async () => {
      try {
        const restored = await authApi.refreshSession();
        if (active && epochRef.current === startEpoch) {
          applySession(restored);
        }
      } catch {
        if (active && epochRef.current === startEpoch) {
          clearSession();
        }
      } finally {
        if (active) {
          setIsRestoring(false);
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [applySession, clearSession]);

  const selectShop = useCallback(
    async (shopId: number) => {
      if (!accessToken) return;
      const updated = await authApi.selectShop(shopId, accessToken);
      applySession(updated);
    },
    [accessToken, applySession],
  );

  const refreshShops = useCallback(async () => {
    if (!accessToken) return;
    const latest = await authApi.getShops(accessToken);
    setShops(latest);
  }, [accessToken]);

  const forceClearSession = useCallback(() => {
    clearSession();
    channelRef.current?.postMessage({ type: 'LOGOUT' });
  }, [clearSession]);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } finally {
      clearSession();
      channelRef.current?.postMessage({ type: 'LOGOUT' });
    }
  }, [clearSession]);

  const activeShop = shops.find((s) => s.id === activeShopId) ?? null;

  return (
    <AuthContext.Provider
      value={{
        accessToken,
        user,
        shops,
        activeShopId,
        activeShop,
        shopContextVersion,
        isRestoring,
        isAuthenticated: Boolean(accessToken && user),
        applySession,
        selectShop,
        refreshShops,
        forceClearSession,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return ctx;
}
