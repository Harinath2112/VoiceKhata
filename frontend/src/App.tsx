import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { AuthShell } from './components/auth/AuthShell';
import { AuthenticatedHomeView } from './components/auth/AuthenticatedHomeView';
import { JoinShopView } from './components/auth/JoinShopView';
import { LoginView } from './components/auth/LoginView';
import { OtpVerifyView } from './components/auth/OtpVerifyView';
import { RecoverPasswordView } from './components/auth/RecoverPasswordView';
import { RegisterView } from './components/auth/RegisterView';
import { ShopSelectView } from './components/auth/ShopSelectView';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { LanguageProvider } from './contexts/LanguageContext';
import { useTranslation } from './hooks/useTranslation';
import { authApi } from './services/authApi';
import type { AuthCapabilitiesOut, OtpRequestOut, R3Language } from './types/auth';

type AuthStep =
  | { kind: 'login' }
  | { kind: 'register' }
  | { kind: 'join' }
  | { kind: 'recover' }
  | {
      kind: 'otp';
      mode: 'login' | 'register' | 'join';
      phone: string;
      challenge: OtpRequestOut;
      registerPayload?: {
        shop_name: string;
        location: string;
        phone: string;
        preferred_language: R3Language;
        terms_accepted: boolean;
      };
    };

function AppContent() {
  const { isRestoring, isAuthenticated, activeShopId, applySession } = useAuth();
  const { t } = useTranslation();
  const [step, setStep] = useState<AuthStep>({ kind: 'login' });
  const [loginNotice, setLoginNotice] = useState<string | null>(null);
  const [capabilities, setCapabilities] = useState<AuthCapabilitiesOut>({
    auth_mode: 'password',
    restricted_registration: true,
    password_enabled: true,
    otp_enabled: false,
  });

  useEffect(() => {
    let active = true;
    authApi
      .getCapabilities()
      .then((caps) => {
        if (active) setCapabilities(caps);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  if (isRestoring) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center bg-[#F8FAF9] text-[#0F172A]">
        <Loader2 className="h-8 w-8 animate-spin text-[#064E3B]" />
        <p className="mt-3 text-sm font-semibold">{t('auth.restoringSession')}</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <AuthShell>
        {step.kind === 'login' && (
          <LoginView
            otpEnabled={capabilities.otp_enabled}
            notice={loginNotice}
            onAuthenticated={(session) => {
              setLoginNotice(null);
              applySession(session);
            }}
            onOtpSent={
              capabilities.otp_enabled
                ? (phone, challenge) => setStep({ kind: 'otp', mode: 'login', phone, challenge })
                : undefined
            }
            onSwitchToRegister={() => {
              setLoginNotice(null);
              setStep({ kind: 'register' });
            }}
            onSwitchToJoin={() => {
              setLoginNotice(null);
              setStep({ kind: 'join' });
            }}
            onSwitchToRecover={() => {
              setLoginNotice(null);
              setStep({ kind: 'recover' });
            }}
          />
        )}
        {step.kind === 'join' && (
          <JoinShopView
            onAuthenticated={(session) => {
              setLoginNotice(null);
              applySession(session);
            }}
            onSwitchToLogin={() => setStep({ kind: 'login' })}
          />
        )}
        {step.kind === 'register' && (
          <RegisterView
            restrictedRegistration={capabilities.restricted_registration}
            onAuthenticated={(session) => {
              setLoginNotice(null);
              applySession(session);
            }}
            onSwitchToLogin={() => setStep({ kind: 'login' })}
          />
        )}
        {step.kind === 'recover' && (
          <RecoverPasswordView
            onRecovered={(msg) => {
              setLoginNotice(msg);
              setStep({ kind: 'login' });
            }}
            onSwitchToLogin={() => setStep({ kind: 'login' })}
          />
        )}
        {step.kind === 'otp' && capabilities.otp_enabled && (
          <OtpVerifyView
            mode={step.mode}
            phone={step.phone}
            initialChallenge={step.challenge}
            onResendOtp={async () => {
              if (step.mode === 'login') {
                return authApi.requestLoginOtp(step.phone);
              }
              if (step.mode === 'join') {
                return authApi.requestJoinOtp(step.phone);
              }
              if (step.registerPayload) {
                return authApi.requestRegistrationOtp(step.registerPayload);
              }
              throw new Error('Please return to registration form to request a new OTP.');
            }}
            onVerified={(session) => {
              applySession(session);
              setStep({ kind: 'login' });
            }}
            onChangeNumber={() =>
              setStep({
                kind: step.mode === 'register' ? 'register' : step.mode === 'join' ? 'join' : 'login',
              })
            }
          />
        )}
      </AuthShell>
    );
  }

  if (activeShopId === null) {
    return <ShopSelectView />;
  }

  return <AuthenticatedHomeView />;
}

function AppRouter() {
  const { user, activeShop } = useAuth();
  return (
    <LanguageProvider
      userId={user?.id ?? null}
      userPreferredLanguage={user?.preferred_language ?? null}
      shopDefaultLanguage={activeShop?.default_language ?? null}
    >
      <AppContent />
    </LanguageProvider>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <AppRouter />
    </AuthProvider>
  );
}
