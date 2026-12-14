import type { Dispatch, FormEvent, SetStateAction } from 'react';
import { useEffect, useRef, useState } from 'react';
import { setAccessToken } from '../../utils/authClient';
import type { UserSession } from '../../types/chessmind';
type AuthMode = 'admin' | 'login' | 'register';

interface AuthModalProps {
  visible: boolean;
  authMode: AuthMode;
  setAuthMode: Dispatch<SetStateAction<AuthMode>>;
  loginName: string;
  setLoginName: Dispatch<SetStateAction<string>>;
  loginEmail: string;
  setLoginEmail: Dispatch<SetStateAction<string>>;
  loginPassword: string;
  setLoginPassword: Dispatch<SetStateAction<string>>;
  loginBusy: boolean;
  loginError: string | null;
  setLoginError: Dispatch<SetStateAction<string | null>>;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  onGoogleSuccess: (token: string, user: UserSession) => void;
}

export function AuthModal({
  visible, authMode, setAuthMode, loginName, setLoginName, loginEmail, setLoginEmail,
  loginPassword, setLoginPassword, loginBusy, loginError, setLoginError, onSubmit, onGoogleSuccess

}: AuthModalProps) {
  if (!visible) return null;

  const startGoogleLogin = () => {
  setLoginError(null);

  const origin = window.location.origin;
  let popup: Window | null = null;
  let closeCheck: number | undefined;
  let timeoutId: number | undefined;

  const cleanup = () => {
    window.removeEventListener('message', handleGoogleMessage);

    if (closeCheck !== undefined) {
      window.clearInterval(closeCheck);
    }

    if (timeoutId !== undefined) {
      window.clearTimeout(timeoutId);
    }
  };

  const handleGoogleMessage = (event: MessageEvent) => {
    if (event.origin !== origin) return;

    const data = event.data as {
      type?: string;
      ok?: boolean;
      access_token?: string;
      user?: UserSession;
      error?: string;
    };

    if (!data || data.type !== 'chessmind-auth') return;

    cleanup();

    if (popup && !popup.closed) {
      popup.close();
    }

    if (
      data.ok &&
      typeof data.access_token === 'string' &&
      data.access_token &&
      data.user
    ) {
      onGoogleSuccess(data.access_token, data.user);
    } else {
      setLoginError(data.error || 'Не вдалося увійти через Google.');
    }
  };

  window.addEventListener('message', handleGoogleMessage);

  popup = window.open(
    '/api/auth/google/start',
    'chessmind-google-oauth',
    'width=500,height=650,menubar=no,toolbar=no',
  );

  if (!popup) {
    cleanup();
    setLoginError('Браузер заблокував popup. Дозвольте спливаючі вікна для ChessMind.');
    return;
  }

  closeCheck = window.setInterval(() => {
    if (popup?.closed) {
      cleanup();
    }
  }, 500);

  timeoutId = window.setTimeout(() => {
    cleanup();

    if (popup && !popup.closed) {
      popup.close();
    }

    setLoginError('Час очікування авторизації Google вичерпано.');
  }, 300000);
};
  return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="w-full max-w-sm bg-[#121722] border border-white/15 rounded-xl p-6 shadow-2xl space-y-4">
            <div>
              <h1 className="text-lg font-semibold text-white">Вхід у ChessMind</h1>
              <p className="text-xs text-slate-400 mt-1">
                Для адміністратора введіть дані з налаштувань сервера.
              </p>
            </div>

            <div className="grid grid-cols-3 gap-1 bg-[#0B0E14] border border-white/10 rounded-lg p-1 text-xs">
              <button
                type="button"
                onClick={() => {
                  setAuthMode('login');
                  setLoginError(null);
                }}
                className={`py-1.5 rounded-md font-medium transition-colors ${
                  authMode === 'login'
                    ? 'bg-[#1E2638] text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Гравець
              </button>
              <button
                type="button"
                onClick={() => {
                  setAuthMode('register');
                  setLoginError(null);
                }}
                className={`py-1.5 rounded-md font-medium transition-colors ${
                  authMode === 'register'
                    ? 'bg-[#1E2638] text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Реєстрація
              </button>
              <button
                type="button"
                onClick={() => {
                  setAuthMode('admin');
                  setLoginError(null);
                }}
                className={`py-1.5 rounded-md font-medium transition-colors ${
                  authMode === 'admin'
                    ? 'bg-[#1E2638] text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Адмін
              </button>


            </div>

            <form onSubmit={onSubmit} className="space-y-3">
              {(authMode === 'register' || authMode === 'admin') && (
                <div>
                  <label className="block text-xs font-medium text-slate-300 mb-1">
                    {authMode === 'admin' ? 'Імʼя адміністратора' : 'Імʼя гравця'}
                  </label>
                  <input
                    type="text"
                    required
                    value={loginName}
                    onChange={(e) => setLoginName(e.target.value)}
                    placeholder="Ваше імʼя"
                    className="w-full bg-[#0B0E14] border border-white/15 focus:border-[#D4A359] focus:outline-none rounded-lg px-3 py-2 text-sm text-white placeholder:text-slate-500"
                  />
                </div>
              )}

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  {authMode === 'admin' ? 'Gmail адміністратора' : 'Електронна пошта'}
                </label>
                <input
                  type="email"
                  required
                  value={loginEmail}
                  onChange={(e) => setLoginEmail(e.target.value)}
                  placeholder="player@example.com"
                  className="w-full bg-[#0B0E14] border border-white/15 focus:border-[#D4A359] focus:outline-none rounded-lg px-3 py-2 text-sm text-white placeholder:text-slate-500"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  {authMode === 'admin' ? 'Секрет із ADMIN_LOGIN_SECRET' : 'Пароль'}
                </label>
                <input
                  type="password"
                  required
                  minLength={authMode === 'admin' ? 32 : 8}
                  value={loginPassword}
                  onChange={(e) => setLoginPassword(e.target.value)}
                  placeholder={authMode === 'admin' ? 'Мінімум 32 символи' : 'Мінімум 8 символів'}
                  className="w-full bg-[#0B0E14] border border-white/15 focus:border-[#D4A359] focus:outline-none rounded-lg px-3 py-2 text-sm text-white placeholder:text-slate-500"
                />
              </div>

              {loginError && <p className="text-xs text-red-400 leading-relaxed">{loginError}</p>}

              <button
                type="submit"
                disabled={loginBusy}
                className="w-full py-2.5 px-4 rounded-lg bg-[#D4A359] hover:bg-[#DFB26B] disabled:opacity-50 text-[#0B0E14] text-sm font-semibold transition-colors"
              >
                {loginBusy
                  ? 'Зачекайте...'
                  : authMode === 'admin'
                    ? 'Увійти як адміністратор'
                    : authMode === 'register'
                      ? 'Створити акаунт'
                      : 'Увійти'}
              </button>
            </form>
            {authMode !== 'admin' && (
              <div className="space-y-3">
                <div className="flex items-center gap-3">
                  <div className="h-px flex-1 bg-white/10" />
                  <span className="text-xs text-slate-500">або</span>
                  <div className="h-px flex-1 bg-white/10" />
                </div>

                <button
                  type="button"
                  onClick={startGoogleLogin}
                  disabled={loginBusy}
                  className="w-full flex items-center justify-center gap-2 py-2.5 px-4 rounded-lg bg-white hover:bg-slate-100 disabled:opacity-50 text-slate-900 text-sm font-semibold transition-colors"
                >
                  <svg viewBox="0 0 48 48" className="w-5 h-5" aria-hidden="true">
                    <path fill="#4285F4" d="M43.6 24.5c0-1.4-.1-2.8-.4-4.1H24v7.8h11c-.5 2.5-1.9 4.6-4 6v5h6.5c3.8-3.5 6.1-8.6 6.1-14.7Z" />
                    <path fill="#34A853" d="M24 44c5.5 0 10.1-1.8 13.5-4.8l-6.5-5c-1.8 1.2-4.1 1.9-7 1.9-5.3 0-9.8-3.6-11.4-8.4H6v5.1C9.4 39.4 16.2 44 24 44Z" />
                    <path fill="#FBBC05" d="M12.6 27.7a12 12 0 0 1 0-7.4v-5.1H6a20 20 0 0 0 0 17.6l6.6-5.1Z" />
                    <path fill="#EA4335" d="M24 11.9c3 0 5.7 1 7.8 3.1l5.8-5.8C34.1 5.9 29.5 4 24 4 16.2 4 9.4 8.6 6 15.2l6.6 5.1c1.6-4.8 6.1-8.4 11.4-8.4Z" />
                  </svg>
                  Увійти через Google
                </button>
              </div>
            )}
          </div>
        </div>
  );
}
