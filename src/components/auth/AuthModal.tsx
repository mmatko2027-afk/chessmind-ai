import type { Dispatch, FormEvent, SetStateAction } from 'react';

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
}

export function AuthModal({
  visible, authMode, setAuthMode, loginName, setLoginName, loginEmail, setLoginEmail,
  loginPassword, setLoginPassword, loginBusy, loginError, setLoginError, onSubmit,
}: AuthModalProps) {
  if (!visible) return null;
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
          </div>
        </div>
  );
}
