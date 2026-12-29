document.getElementById('login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const tokenInput = document.getElementById('token');
  const error = document.getElementById('login-error');
  if (error) error.hidden = true;
  if (typeof clearFieldError === 'function') clearFieldError(tokenInput);

  const token = tokenInput.value;
  try {
    const data = await apiFetch('/api/auth/login', {
      method: 'POST',
      body: { token },
    });
    if (data && data.authenticated) {
      window.location.href = '/dashboard';
      return;
    }
  } catch (err) {
    const msg = err.message || 'Invalid access token.';
    if (error) {
      error.textContent = msg;
      error.hidden = false;
    }
    if (typeof setFieldError === 'function') setFieldError(tokenInput, msg);
  }
});
