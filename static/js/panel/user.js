// The logged-in user and the server the page shows, embedded in the page by
// the server (templates/index.html). The server checks every action on its
// own: this only decides what the page offers.

const data = JSON.parse(document.getElementById('panel-user').textContent);

export const user = { name: data.name, root: data.root };

// { id, name } of the server the page shows, or null when the user can't see any.
export const server = data.server;

export function can(capability) {
  return data.capabilities.includes(capability);
}
