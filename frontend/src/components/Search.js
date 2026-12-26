import {
  Table,
  Header,
  HeaderRow,
  HeaderCell,
  Body,
  Row,
  Cell,
} from '@table-library/react-table-library/table';
import React from 'react';
import axios from "axios"
import { fullAddress } from '../address';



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

    const data = {
        nodes: results
    };
   
    return (
    <div className="main">
    <h1>Find your landlord</h1>
    <p className="lead">Type in your address or landlord name.</p>
    <input className="form-control me-2" id="search" type="text" autoComplete="off" onChange={event => setQuery(event.target.value)} />
    <p className="mt-3" role="status">
      {status || (total > results.length && results.length > 0
        && `Showing the first ${results.length} of ${total} properties. Add a house number or more of the name to narrow it down.`)}
    </p>
    <Table data={data}>
      {(tableList) => (
        <>
            <Header>
              <HeaderRow>
                <HeaderCell>Property Address</HeaderCell>
                <HeaderCell>Owner/Landlord Name</HeaderCell>
                <HeaderCell>Also Known As</HeaderCell>
              </HeaderRow>
            </Header>

              <Body>
                {tableList.map((item) => (
                  <Row key={item.id} item={item}>
                    <Cell>{fullAddress(item.address)}</Cell>
                    <Cell><a href={"/landlord/" + item.group_id}>{item.landlord?.name}</a></Cell>
                    <Cell>{item.landlord?.aliases}</Cell>
                  </Row>
                ))}
              </Body>
        </>
      )}
    </Table>
    </div>
  );

}