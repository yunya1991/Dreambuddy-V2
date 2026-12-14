export {};

const mockHandleValuation = jest.fn();

jest.mock('@/lib/valuation/dashboard-server', () => ({
  handleValuationRequest: (...args: unknown[]) => mockHandleValuation(...args),
}));

jest.mock('next/server', () => ({
  NextResponse: {
    json: (body: unknown, init?: { status?: number }) => ({ body, status: init?.status ?? 200 }),
  },
}));

function request(search = '') {
  return { nextUrl: { searchParams: new URLSearchParams(search) } };
}

beforeEach(() => {
  mockHandleValuation.mockReset();
  mockHandleValuation.mockResolvedValue({ status: 200, marker: 'valuation' });
});

describe('fundamental valuation route wiring', () => {
  it('delegates GET valuation paths before legacy aggregator handling', async () => {
    const { GET } = require('./route');
    const response = await GET(request('q=BTC'), {
      params: Promise.resolve({ path: ['valuation', 'overview'] }),
    });
    expect(response).toEqual({ status: 200, marker: 'valuation' });
    expect(mockHandleValuation).toHaveBeenCalledWith(
      ['valuation', 'overview'],
      expect.any(URLSearchParams),
      'GET',
    );
  });

  it('passes POST through so valuation handler returns 405', async () => {
    const { POST } = require('./route');
    await POST(request(), {
      params: Promise.resolve({ path: ['valuation', 'overview'] }),
    });
    expect(mockHandleValuation).toHaveBeenCalledWith(
      ['valuation', 'overview'],
      expect.any(URLSearchParams),
      'POST',
    );
  });
});
