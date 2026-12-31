import { Nav, Navbar } from "react-bootstrap";
import { useLocation } from "react-router-dom";

// Marks the page the reader is on, for the eye and for screen readers.
function MenuLink({ href, children }) {
	const { pathname } = useLocation();
	const isCurrent = (pathname.replace(/\/+$/, "") || "/") === href;
	return <Nav.Link href={href} aria-current={isCurrent ? "page" : undefined}>{children}</Nav.Link>;
}

const Navigationbar = () => {
	return (
	<>
		<Navbar bg="bg-white" expand="md">
	    <a className="navbar-brand d-lg-none d-md-none" href="/">
	    	<img src="/logo.png" alt="Albany Landlord Report Card" height="100" />
	  	</a>
	        <Navbar.Toggle aria-controls="basic-navbar-nav" />
	        <Navbar.Collapse id="basic-navbar-nav">
	          <Nav className="m-auto align-items-center">
	            <MenuLink href="/">Search</MenuLink>
	            <MenuLink href="/about">About</MenuLink>
	            <Navbar.Brand className="brand-center d-none d-lg-block d-md-block" href="/"><img src="/logo.png" alt="Albany Landlord Report Card" height="100" /></Navbar.Brand>
	            <MenuLink href="/action">Take Action</MenuLink>
	            <MenuLink href="/faq">FAQ</MenuLink>
	          </Nav>
	        </Navbar.Collapse>
	    </Navbar>
    </>
	);
}

export default Navigationbar;