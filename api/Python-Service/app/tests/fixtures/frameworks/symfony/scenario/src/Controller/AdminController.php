<?php

namespace App\Controller;

use Symfony\Bundle\FrameworkBundle\Controller\AbstractController;
use Symfony\Component\HttpFoundation\Response;
use Symfony\Component\Routing\Attribute\Route;

final class AdminController extends AbstractController
{
    // Guarded by access_control (^/admin).
    #[Route('/admin/reports', name: 'admin_reports', methods: ['GET'])]
    public function reports(): Response
    {
        return new Response('reports');
    }

    // Public by access_control (^/login).
    #[Route('/login', name: 'login', methods: ['GET', 'POST'])]
    public function login(): Response
    {
        return new Response('login');
    }
}
