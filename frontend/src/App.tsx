import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { AuthShell } from './components/auth/AuthShell';
import { AuthenticatedHomeView } from './components/auth/AuthenticatedHomeView';
import { JoinShopView } from './components/auth/JoinShopView';
import { LoginView } from './components/auth/LoginView';
import { OtpVerifyView } from './components/auth/OtpVerifyView';
import { RegisterView } from './components/auth/RegisterView';
import { ShopSelectView } from './components/auth/ShopSelectView';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { LanguageProvider } from './contexts/LanguageContext';
import { useTranslation } from './hooks/useTranslation';
import { authApi } from './services/authApi';
import type { OtpRequestOut, R3Language } from './types/auth';

type AuthStep =
  | { kind: 'login' }
  | { kind: 'register' }
  | { kind: 'join' }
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
            onOtpSent={(phone, challenge) =>
              setStep({ kind: 'otp', mode: 'login', phone, challenge })
            }
            onSwitchToRegister={() => setStep({ kind: 'register' })}
            onSwitchToJoin={() => setStep({ kind: 'join' })}
          />
        )}
        {step.kind === 'join' && (
          <JoinShopView
            onOtpSent={(phone, challenge) =>
              setStep({ kind: 'otp', mode: 'join', phone, challenge })
            }
            onSwitchToLogin={() => setStep({ kind: 'login' })}
          />
        )}
        {step.kind === 'register' && (
          <RegisterView
            onOtpSent={(phone, challenge, registerPayload) =>
              setStep({ kind: 'otp', mode: 'register', phone, challenge, registerPayload })
            }
            onSwitchToLogin={() => setStep({ kind: 'login' })}
          />
        )}
        {step.kind === 'otp' && (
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
