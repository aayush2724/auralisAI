import axios from 'axios';
import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient();

// In development, use relative '/api' so Vite proxy handles it and prevents CORS preflights.
// In production, use VITE_API_URL to point directly to the deployed backend.
export const API_BASE = import.meta.env.DEV ? '/api' : (import.meta.env.VITE_API_URL || '/api');

const client = axios.create({
  baseURL: API_BASE,
  timeout: 30000,
});

import { useAuthStore } from '../store/authStore';

export const chatClient = axios.create({
  baseURL: API_BASE,
  timeout: 120000,
});

function attachAuthInterceptors(instance: import('axios').AxiosInstance) {
  instance.interceptors.request.use(
    (config) => {
      const token = sessionStorage.getItem('auralis_token');
      if (token) {
        config.headers.Authorization = `Bearer ${token}`;
      }
      return config;
    },
    (error) => Promise.reject(error)
  );

  instance.interceptors.response.use(
    (response) => {
      const sentToken = response.config.headers.Authorization;
      const currentToken = sessionStorage.getItem('auralis_token');
      if (sentToken !== (currentToken ? `Bearer ${currentToken}` : undefined)) {
        throw new axios.CanceledError('Authentication changed');
      }
      return response;
    },
    (error) => {
      const sentToken = error.config?.headers?.Authorization;
      const currentToken = sessionStorage.getItem('auralis_token');
      if (sentToken !== (currentToken ? `Bearer ${currentToken}` : undefined)) {
        return Promise.reject(new axios.CanceledError('Authentication changed'));
      }
      if (error.response?.status === 401) {
        useAuthStore.getState().clearToken();
      }
      return Promise.reject(error);
    }
  );
}

attachAuthInterceptors(client);
attachAuthInterceptors(chatClient);

export async function chatRequest<T>(reqBody: unknown): Promise<T> {
  // A timed-out POST may already have saved a turn or sent a handoff.
  const { data } = await chatClient.post<T>('/chat', reqBody);
  return data;
}

export default client;


if (typeof window !== 'undefined') {
    window.addEventListener('auralis:auth-changed', () => queryClient.clear());
}
