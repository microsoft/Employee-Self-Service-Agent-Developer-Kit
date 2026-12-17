import type { Agent } from '../shared/contracts';

export const agents: Agent[] = [
  {
    agentId: 'T_11111111-1111-4111-8111-111111111111.aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    name: 'Research partner', provider: 'Example publisher'
  },
  {
    agentId: 'sample-agent:delivery/v2?edition=preview',
    name: 'Delivery guide', provider: 'Example publisher'
  }
];
export const alpha = agents[0]!;
export const beta = agents[1]!;
