import React from 'react';
import axios from "axios"
import { fullAddress } from '../address';


function foundText(shown, total) {
    if (total > shown) return `Showing the first ${shown} of ${total} properties. Add a house number or more of the name to narrow it down.`;
    return total === 1 ? "1 property found." : `${total} properties found.`;
}

export default function Search() {
    React.useEffect(() => {
        document.title = 'Albany Landlord Report Card';
    });

    const [query, setQuery] = React.useState("") 
    const [results, setResults] = React.useState([])
    const [total, setTotal] = React.useState(0)
    const [status, setStatus] = React.useState("")

    React.useEffect(() => {
        const text = query.trim();
        if (text.length === 0) {
            setResults([]);
            setStatus("");
            return;
        }
        // Wait until typing pauses, and drop answers to a search that has since changed.
        let current = true;
        const timer = setTimeout(async () => {
            try {
                const found = await axios.get("/api/search", { params: { query: text } });
                const landlordIds = found.data.map(a => a.group_id);
                const landlords = await axios.post("/api/landlords/", { "ids": landlordIds });
                if (!current) return;
                setResults(found.data.map(a => ({ ...a, landlord: landlords.data[a.group_id] })));
                setTotal(Number(found.headers["x-total-count"]) || found.data.length);
                setStatus(found.data.length ? "" : "No addresses or owners match.");
            } catch {
                if (current) setStatus("The search didn’t load. Please try again.");
            }
        }, 250);
        return () => { current = false; clearTimeout(timer); };
    }, [query]);

    return (
    <div className="main font-typewriter">
    <h1 className="font-handwritten">Find your landlord</h1>
    <label className="lead d-block mb-3" htmlFor="search">Type in your address or landlord name.</label>
    <input className="form-control me-2" id="search" type="text" autoComplete="off" onChange={event => setQuery(event.target.value)} />
    <p className="mt-3" role="status">
      {status || (results.length > 0 && foundText(results.length, total))}
    </p>
    {results.length > 0 && <table className="table search-results">
      <thead>
        <tr>
          <th scope="col">Property Address</th>
          <th scope="col">Owner/Landlord Name</th>
          <th scope="col">Also Known As</th>
        </tr>
      </thead>
      <tbody>
        {results.map((item) => (
          <tr key={item.id}>
            <td className="search-address"><a href={"/property/" + item.id}>{fullAddress(item.address)}</a></td>
            <td>
              <span className="search-label">Owner: </span>
              <a href={"/landlord/" + item.group_id}>{item.landlord?.name}</a>
            </td>
            <td className="search-aliases">
              {item.landlord?.aliases && <><span className="search-label">Also known as: </span>{item.landlord.aliases}</>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>}
    </div>
  );

}