import { useAppState } from "../../store/appStore";

export function SessionSearch() {
  const { state, actions } = useAppState();

  return (
    <>
      <label className="sidebar-search-label" htmlFor="session-search-react">
        Search history
      </label>
      <input
        id="session-search-react"
        className="session-search"
        type="search"
        placeholder="Search chats..."
        value={state.session.searchQuery}
        onChange={actions.setSearchQuery}
      />
    </>
  );
}
