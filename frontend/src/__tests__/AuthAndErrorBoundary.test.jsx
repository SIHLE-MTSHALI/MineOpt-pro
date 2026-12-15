import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ErrorBoundary from '../components/ui/ErrorBoundary';
import { ToastProvider, useToast } from '../context/ToastContext';
import LoginPage from '../pages/LoginPage';

jest.mock('../context/AuthContext', () => ({
  useAuth: () => ({
    login: jest.fn().mockResolvedValue({ username: 'planner' }),
    register: jest.fn().mockResolvedValue({ username: 'planner' }),
    user: null,
    isAuthenticated: false,
    loading: false,
  }),
}));

function ExplodingChild({ shouldThrow }) {
  if (shouldThrow) {
    throw new Error('Simulated Three.js crash');
  }
  return <div>Healthy Child</div>;
}

function ToastTrigger() {
  const { showToast } = useToast();
  return (
    <div>
      <button type="button" onClick={() => showToast('String toast ok', 'success')}>
        Trigger String
      </button>
      <button
        type="button"
        onClick={() => showToast({ type: 'warning', message: 'Object toast ok' })}
      >
        Trigger Object
      </button>
    </div>
  );
}

describe('ErrorBoundary, ToastContext & LoginPage', () => {
  test('ErrorBoundary renders recovery UI without crashing on process.env', () => {
    const spy = jest.spyOn(console, 'error').mockImplementation(() => {});
    render(
      <ErrorBoundary fallbackTitle="Test Recovery">
        <ExplodingChild shouldThrow />
      </ErrorBoundary>
    );
    expect(screen.getByText('Test Recovery')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Recover View/i })).toBeInTheDocument();
    spy.mockRestore();
  });

  test('ToastProvider safely renders both string and object toast arguments', () => {
    render(
      <ToastProvider>
        <ToastTrigger />
      </ToastProvider>
    );
    fireEvent.click(screen.getByText('Trigger String'));
    expect(screen.getByText('String toast ok')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Trigger Object'));
    expect(screen.getByText('Object toast ok')).toBeInTheDocument();
  });

  test('LoginPage renders clean sign-in form with no hardcoded admin/admin demo button', () => {
    render(
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>
    );
    expect(screen.getByLabelText(/Username/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Password/i)).toBeInTheDocument();
    expect(screen.queryByText(/Quick Demo/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/admin\/admin/i)).not.toBeInTheDocument();
  });
});
