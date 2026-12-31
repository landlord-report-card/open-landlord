import React from 'react';
import Accordion from 'react-bootstrap/Accordion';
import Card from 'react-bootstrap/Card';


// A short message on one index card, like the ones on the landlord and property pages.
export function PageCard({ title, children }) {
  return (
    <Card className="page-card font-typewriter">
      <Card.Body>
        <h1 className="title-row text-center font-handwritten">{title}</h1>
        <div className="ruled">{children}</div>
      </Card.Body>
    </Card>
  );
}

// A page of text, with an index card for each section.
export function CardPage({ title, children }) {
  return (
    <>
      <h1 className="page-title text-center font-handwritten">{title}</h1>
      {children}
    </>
  );
}

// One question or topic on its own card. The title is optional.
export function CardSection({ title, children }) {
  return (
    <Card as="section" className="page-card font-typewriter">
      <Card.Body>
        {title && <h2 className="title-row font-handwritten">{title}</h2>}
        <div className="ruled">{children}</div>
      </Card.Body>
    </Card>
  );
}

// A card that shows only its title until it is opened.
export function FoldedCardSection({ title, children }) {
  return (
    <Card as="section" className="page-card font-typewriter">
      <Accordion>
        <Accordion.Item eventKey="0">
          <Accordion.Header className="title-row">
            <span className="accordion-title font-handwritten">{title}</span>
          </Accordion.Header>
          <Accordion.Body className="ruled">{children}</Accordion.Body>
        </Accordion.Item>
      </Accordion>
    </Card>
  );
}
